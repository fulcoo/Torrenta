import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse


class FakeQB(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.server.bypass or self.headers.get('Cookie') == 'SID=test' else 403)
        self.end_headers()

    def do_POST(self):
        body = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
        self.send_response(200)
        ok = body == {'username': ['admin'], 'password': ['test-secret']}
        if ok:
            self.send_header('Set-Cookie', 'SID=test; HttpOnly')
        self.end_headers()
        self.wfile.write(b'Ok.' if ok else b'Fails.')

    def log_message(self, *args):
        pass


class SessionTests(unittest.TestCase):
    def serve(self, handler):
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.addCleanup(httpd.server_close)
        threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        return httpd

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = Path(directory.name) / 'user_settings.json'
        self.settings.write_text('{}')
        self.qb = self.serve(FakeQB)
        self.qb.bypass = False
        url = f'http://127.0.0.1:{self.qb.server_port}'
        self.enterContext(patch.dict(os.environ, DATA_DIR=directory.name, TRIM_PKGVAR='',
                                     QBITTORRENT_USER='admin', QBITTORRENT_PASS='test-secret',
                                     NO_PROXY='127.0.0.1'))
        from scripts import server
        self.enterContext(patch.multiple(server, DATA_DIR=directory.name, parsed_qb=urlparse(url),
                                         QBITTORRENT_URL=url, QBITTORRENT_HOST=urlparse(url).netloc))
        self.app = self.serve(server.DockerTorrentaHandler)
        self.app.web_root = directory.name
        self.app.direct_password = None
        self.app.sessions = {}
        self.app.session_lock = threading.Lock()
        self.cookies = ''
        self.credentials = {'username': 'admin', 'password': 'test-secret'}

    def request(self, path, method='GET', body=None):
        conn = HTTPConnection('127.0.0.1', self.app.server_port, timeout=3)
        try:
            conn.request(method, '/api/' + path, json.dumps(body) if body else None,
                         {'Content-Type': 'application/json', 'Cookie': self.cookies})
            response = conn.getresponse()
            headers = response.headers
            self.assertNotIn('Access-Control-Allow-Origin', headers)
            if path == 'torrenta-session' and method == 'POST' and response.status == 200:
                cookies = headers.get_all('Set-Cookie')
                self.assertTrue(all('HttpOnly' in cookie for cookie in cookies))
                self.cookies = '; '.join(cookie.split(';')[0] for cookie in cookies)
            if path == 'torrenta-autologin' and response.status == 204:
                cookie = headers['Set-Cookie']
                self.assertIn('HttpOnly', cookie)
                self.cookies += '; ' + cookie.split(';')[0]
            data = response.read()
            self.assertNotIn(b'test-secret', data)
            return response.status, data
        finally:
            conn.close()

    def test_requires_session_and_revokes_logout(self):
        for path in ('user-settings', 'torrenta-autologin', 'v2/app/version'):
            self.assertEqual(self.request(path)[0], 401)
        self.assertEqual(self.request('user-settings', 'POST', self.credentials)[0], 401)
        self.assertEqual(self.request('torrenta-session', 'POST', dict(self.credentials, password='wrong'))[0], 401)
        self.assertEqual(self.request('torrenta-session', 'POST', self.credentials)[0], 200)
        self.assertEqual(self.request('v2/app/version')[0], 200)
        self.assertEqual(self.request('torrenta-autologin')[0], 405)
        self.assertEqual(self.request('torrenta-session', 'DELETE')[0], 200)
        self.assertEqual(self.request('user-settings')[0], 401)

    def test_bypass_needs_configured_password(self):
        self.qb.bypass = True
        self.assertEqual(self.request('torrenta-session', 'POST', dict(self.credentials, password='wrong'))[0], 401)
        self.assertEqual(self.request('torrenta-session', 'POST', self.credentials)[0], 200)

    def test_fnos_direct_login_exchanges_server_secret_for_cookie(self):
        from scripts import server
        self.app.RequestHandlerClass = server.DirectTorrentaHandler
        self.app.direct_password = 'independent'
        self.assertEqual(self.request('torrenta-autologin', 'POST')[0], 401)
        login = dict(self.credentials, password='independent')
        self.assertEqual(self.request('torrenta-session', 'POST', login)[0], 200)
        self.assertEqual(self.request('torrenta-autologin', 'POST'), (204, b''))
        self.assertEqual(self.request('v2/app/version')[0], 200)

    def test_bad_settings_are_distinct_from_first_use(self):
        self.assertEqual(self.request('torrenta-session', 'POST', self.credentials)[0], 200)
        for raw in ('', '{', '[]'):
            self.settings.write_text(raw)
            self.assertEqual(self.request('user-settings')[0], 503)
            self.assertEqual(self.settings.read_text(), raw)
        self.settings.unlink()
        self.assertEqual(self.request('user-settings'), (200, b'{}'))

    def test_filters_legacy_settings_and_writes(self):
        legacy = {'security': {'authPassword': 'test-secret', 'authEnabled': True}}
        self.settings.write_text(json.dumps(legacy))
        self.assertEqual(self.request('torrenta-session', 'POST', self.credentials)[0], 200)
        self.assertEqual(json.loads(self.request('user-settings')[1]), {'security': {'authEnabled': True}})
        from scripts import server
        server.scrub_legacy_settings()
        self.assertEqual(json.loads(self.settings.read_text()), {'security': {'authEnabled': True}})
        self.assertEqual(self.request('user-settings', 'POST', legacy)[0], 200)
        self.assertNotIn('test-secret', self.settings.read_text())
