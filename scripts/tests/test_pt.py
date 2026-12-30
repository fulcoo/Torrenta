"""Loopback-only Jackett and qB fixtures. No live tracker requests."""
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts.pt.core import Error
from scripts.pt.downloads import match_category, resolve_category, torrent_hash
from scripts.pt.providers import Jackett, detail_url, normalize, parse_magnet_hash, xml
from scripts.pt import routes, redaction

TORRENT = b'd8:announce8:PASSCODE4:infod6:lengthi4e4:name4:test12:piece lengthi4e6:pieces20:01234567890123456789ee'
ITEM = '''<item xmlns:t="http://torznab.com/schemas/2015/feed">
<title>Orange.2024.1080p.WEB-DL.HEVC</title><comments>https://example.invalid/details.php?id=123&amp;passkey=PASSCODE</comments>
<link>{url}/dl/hdsky/?jackett_apikey=PASSCODE</link>
<category>2000</category><category>100401</category><size>4</size>
<t:attr name="category" value="100401"/><t:attr name="seeders" value="3"/>
<t:attr name="peers" value="5"/><t:attr name="downloadvolumefactor" value="0"/>
<t:attr name="uploadvolumefactor" value="2"/></item>'''


class MockService(BaseHTTPRequestHandler):
    def send(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path.startswith('/api/v2.0/'):
            if 'apikey=PASSCODE' not in url.query:
                return self.send(b'', 403)
            if 't=caps' in url.query:
                if hasattr(self.server, 'caps_xml'):
                    return self.send(self.server.caps_xml)
                return self.send(b'<caps><categories><category id="100401" name="Movies"/><category id="4050" name="PC/Games"/></categories></caps>')
            if 't=indexers' in url.query:
                if hasattr(self.server, 'reply'):
                    return self.send(*self.server.reply)
                return self.send(b'<indexers><indexer id="hdsky"><title>HDSky</title><link>https://hdsky.me/</link><type>private</type></indexer></indexers>')
            self.server.searches += 1
            self.server.last_search_query = url.query
            if hasattr(self.server, 'search_xml'):
                return self.send(self.server.search_xml)
            return self.send(('<rss><channel>' + ITEM.format(url=self.server.url) + '</channel></rss>').encode())
        if url.path.startswith('/dl/magnet-redirect/'):
            self.send_response(302)
            self.send_header('Location', 'magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=test')
            self.end_headers()
            return
        if url.path.startswith('/dl/bad-redirect/'):
            self.send_response(302)
            self.send_header('Location', 'http://evil.invalid/steal')
            self.end_headers()
            return
        if url.path.startswith('/dl/'):
            self.server.fetches += 1
            return self.send(TORRENT)
        if url.path.endswith('/app/version'):
            return self.send(b'', 403)
        if self.headers.get('Cookie') != 'SID=valid':
            return self.send(b'', 403)
        if url.path.endswith('/categories'):
            return self.send(json.dumps(self.server.cats).encode())
        if url.path.endswith('/info'):
            return self.send(json.dumps(self.server.rows).encode())
        return self.send(b'', 404)

    def do_POST(self):
        payload = self.rfile.read(int(self.headers['Content-Length']))
        if self.path.endswith('/auth/login'):
            self.send_response(200)
            self.send_header('Set-Cookie', 'SID=valid; HttpOnly')
            self.end_headers()
            return self.wfile.write(b'Ok.')
        if self.path.endswith('/torrents/add') and self.headers.get('Cookie') == 'SID=valid':
            self.server.submits.append(payload)
            self.server.rows.append(dict(hash=torrent_hash(TORRENT), category='movie',
                                         save_path='/films', tracker='PASSCODE', magnet_uri='PASSCODE'))
            return self.send(b'Ok.')
        self.send(b'', 404)

    def log_message(self, *args):
        pass


class PTTests(unittest.TestCase):
    def serve(self, cls):
        server = ThreadingHTTPServer(('127.0.0.1', 0), cls)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DATA_DIR=tmp.name, TRIM_PKGVAR='', JACKETT_URL='',
                                     JACKETT_API_KEY='', JACKETT_API_KEY_FILE='', JACKETT_PROXY='',
                                     TMDB_TOKEN_FILE='', QBITTORRENT_USER='', NO_PROXY='127.0.0.1'))
        from scripts import server
        self.mock = self.serve(MockService)
        self.mock.cats = {'movie': {'savePath': '/films'}}
        self.mock.rows, self.mock.submits = [], []
        self.mock.fetches = self.mock.searches = 0
        url = self.mock.url = 'http://127.0.0.1:%d' % self.mock.server_port
        self.enterContext(patch.multiple(server, DATA_DIR=tmp.name, QBITTORRENT_URL=url,
                                         QBITTORRENT_HOST=urlsplit(url).netloc, parsed_qb=urlsplit(url)))
        self.app = self.serve(server.DockerTorrentaHandler)
        self.app.web_root = str(Path(tmp.name, 'www'))
        self.app.direct_password = None
        self.app.sessions = {}
        self.app.session_lock = threading.Lock()
        self.cookie = ''
        self.call('pt/sites', status=401)
        self.call('torrenta-session', {'username':'tester','password':'fake'})
        self.call('pt/integrations', {'url':url,'apiKey':'PASSCODE'}, 'PUT')
        self.assertTrue(self.call('pt/integrations')['hasKey'])
        self.site = self.call('pt/sites', dict(indexer='hdsky', name='Sky', timeout=10, interval=1,
                                              enabled=True, categories={'401':'Movie'}))
        self.query = dict(siteId=self.site['id'], searchId='first', query='Orange')

    def call(self, route, data=None, method=None, status=200, headers=None):
        conn = HTTPConnection('127.0.0.1', self.app.server_port, timeout=10)
        try:
            conn.request(method or ('POST' if data is not None else 'GET'), '/api/' + route,
                         json.dumps(data) if data is not None else None,
                         {'Cookie': self.cookie, 'X-Torrenta':'pt', 'Content-Type':'application/json', **(headers or {})})
            res = conn.getresponse()
            self.proof = res.getheader('X-Torrenta')
            if route == 'torrenta-session':
                self.cookie = '; '.join(c.split(';')[0] for c in res.headers.get_all('Set-Cookie'))
            raw = res.read()
            self.assertNotIn(b'PASSCODE', raw)
            self.assertEqual(res.status, status, raw)
            return json.loads(raw)
        finally:
            conn.close()

    def test_proxy_host_rewrite_and_save_readback(self):
        origin = {'Origin':'http://nas.local:5666'}
        body = dict(url='http://192.168.5.2:9117', apiKey='PASSCODE', tmdb='PASSCODE')
        error = self.call('pt/integrations', body, status=400, headers=origin)
        self.assertEqual(error['error'], 'requestOrigin')
        current = self.call('pt/integrations')
        self.assertEqual(current['url'], self.mock.url)
        origin['X-Torrenta'] = self.proof
        saved = self.call('pt/integrations', body, headers=origin)
        result = self.call('pt/integrations')
        self.assertEqual(result['version'], saved['version'])
        self.assertTrue(result['hasKey'] and result['hasTmdb'])
        self.assertEqual(result['url'], body['url'])
        self.call('torrenta-session', {'username':'tester','password':'fake'})
        self.call('pt/integrations', body, status=400, headers=origin)

    def plan(self):
        row = self.call('pt/search', self.query)['rows'][0]
        self.assertEqual(row['detailUrl'], 'https://hdsky.me/details.php?id=123')
        self.assertEqual(row['indexerCategory'], 'Movies')
        self.assertEqual(row['leechers'], 2)
        self.assertEqual(row['downloadFactor'], 0)
        plan = self.call('pt/downloads/prepare', {'resultIds':[row['id']]})
        self.assertEqual(plan['items'][0]['matchedCategory'], 'movie')
        self.assertEqual(self.mock.fetches, 0)
        return dict(id=row['id'], planId=plan['planId'], category='movie', savepath='/films',
                    autoTMM=False, paused=False, addToTopOfQueue=True)

    def test_confirm_once_and_redact(self):
        body = self.plan()
        for _ in range(2):
            self.assertEqual(self.call('pt/downloads/confirm', body)['status'], 'added')
        self.assertEqual(self.mock.fetches, 1)
        self.assertEqual(len(self.mock.submits), 1)
        payload = self.mock.submits[0]
        self.assertIn(b'name="category"\r\n\r\nmovie', payload)
        self.assertIn(b'name="savepath"\r\n\r\n/films', payload)
        self.assertIn(TORRENT, payload)
        self.assertTrue(self.call('v2/torrents/info')[0]['ptProtected'])
        plan = self.call('pt/downloads/prepare', {'resultIds':[body['id']]})
        body['planId'] = plan['planId']
        self.assertEqual(self.call('pt/downloads/confirm', body)['status'], 'duplicate')
        self.assertEqual(len(self.mock.submits), 1)

    def test_category_changed(self):
        body = self.plan()
        self.mock.cats.clear()
        self.assertEqual(self.call('pt/downloads/confirm', body, status=400)['error'], 'changed')
        self.assertEqual(self.mock.fetches, 0)

    def test_explicit_uncategorized_auto(self):
        body = dict(self.plan(), category='', autoTMM=True)
        self.call('pt/downloads/confirm', body)
        self.assertNotIn(b'name="category"', self.mock.submits[0])
        self.assertNotIn(b'name="savepath"', self.mock.submits[0])

    def test_import_diagnostics(self):
        self.assertEqual(self.call('pt/jackett/test', {}), {'count': 1})
        for status, raw, expected in [
            (401, b'<error code="100" description="Invalid API Key"/>', 'jackettKey'),
            (401, b'Access denied PASSCODE', 'jackettHttp401'),
            (403, b'Forbidden PASSCODE', 'jackettHttp403'),
            (200, b'<html>login</html>', 'jackettHtml'),
        ]:
            self.mock.reply = (raw, status)
            self.assertEqual(self.call('pt/jackett/discover', {}, status=400)['error'], expected)

    def test_discover_cache_cancel_and_session(self):
        self.assertEqual(self.call('pt/jackett/discover', {})[0]['indexer'], 'hdsky')
        self.call('pt/search', self.query)
        second = self.call('pt/search', self.query)
        self.assertTrue(second['cached'])
        self.assertEqual(self.mock.searches, 1)
        self.call('pt/search/cancel', {'searchId':'first'})
        self.assertEqual(self.call('pt/search', self.query, status=400)['error'], 'cancelled')
        self.call('torrenta-session', {'username':'other','password':'fake'})
        self.assertEqual(self.call('pt/sites'), [])
        self.call('pt/downloads/prepare', {'resultIds':[second['rows'][0]['id']]}, status=400)

    def test_jackett_sync_and_bulk_actions(self):
        self.mock.reply = (
            b'<indexers>'
            b'<indexer id="hdsky"><title>HDSky Official</title><link>https://hdsky.me/</link><type>private</type></indexer>'
            b'<indexer id="nyaasi"><title>Nyaa.si</title><link>https://nyaa.si/</link><type>public</type></indexer>'
            b'<indexer id="Dot.Indexer"><title>Dot Indexer</title><link>https://dot.example.org/</link><type>semi-private</type></indexer>'
            b'</indexers>',
            200,
        )
        res = self.call('pt/jackett/sync', {})
        self.assertEqual(res['total'], 3)
        self.assertEqual(res['created'], 2)
        self.assertEqual(res['updated'], 1)
        self.assertEqual(res['missing'], 0)
        by_id = {s['indexer']: s for s in res['sites']}
        self.assertEqual(by_id['hdsky']['name'], 'Sky')  # preserves custom name
        self.assertEqual(by_id['hdsky']['address'], 'https://hdsky.me')
        self.assertEqual(by_id['nyaasi']['type'], 'public')
        self.assertEqual(by_id['nyaasi']['address'], 'https://nyaa.si')
        self.assertEqual(by_id['Dot.Indexer']['type'], 'semi-private')

        # Re-sync with nyaasi removed marks it missingInJackett
        self.mock.reply = (
            b'<indexers>'
            b'<indexer id="hdsky"><title>HDSky</title><link>https://hdsky.me/</link><type>private</type></indexer>'
            b'</indexers>',
            200,
        )
        res2 = self.call('pt/jackett/sync', {})
        self.assertEqual(res2['missing'], 2)
        by_id2 = {s['indexer']: s for s in res2['sites']}
        self.assertTrue(by_id2['nyaasi']['missingInJackett'])
        self.assertTrue(by_id2['Dot.Indexer']['missingInJackett'])
        self.assertFalse(by_id2['hdsky']['missingInJackett'])

        # Bulk disable and delete missing
        bulk_dis = self.call('pt/sites/bulk', {'action': 'disable', 'ids': [by_id2['hdsky']['id']]})
        self.assertEqual(bulk_dis['affected'], 1)
        self.assertFalse({s['indexer']: s for s in bulk_dis['sites']}['hdsky']['enabled'])

        missing_ids = [by_id2['nyaasi']['id'], by_id2['Dot.Indexer']['id']]
        bulk_del = self.call('pt/sites/bulk', {'action': 'delete', 'ids': missing_ids})
        self.assertEqual(bulk_del['affected'], 2)
        self.assertEqual(len(bulk_del['sites']), 1)

    def test_imdb_capability_fallback(self):
        # Default mock caps has no movie-search imdbid support -> falls back to t=search&q=
        self.call('pt/search', dict(siteId=self.site['id'], searchId='imdb1', query='tt1234567'))
        self.assertIn('t=search', self.mock.last_search_query)
        self.assertIn('q=tt1234567', self.mock.last_search_query)

        # Caps advertising movie-search imdbid -> uses t=movie&imdbid=
        self.mock.caps_xml = (
            b'<caps><searching><movie-search available="yes" supportedParams="q,imdbid"/></searching>'
            b'<categories><category id="2000" name="Movies"/></categories></caps>'
        )
        self.call('pt/sites/' + self.site['id'], dict(
            indexer='hdsky', name='Sky', timeout=10, interval=1, enabled=True, categories={'401': 'Movie'}
        ), 'PUT')
        # Clear caps cache for fresh fetch
        from scripts.pt import providers as pmod
        pmod.caps_cache.data.clear()
        self.call('pt/search', dict(siteId=self.site['id'], searchId='imdb2', query='tt7654321'))
        self.assertIn('t=movie', self.mock.last_search_query)
        self.assertIn('imdbid=tt7654321', self.mock.last_search_query)

    def test_public_magnet_download_and_redirect_safety(self):
        pub = self.call('pt/sites', dict(
            indexer='nyaasi', name='Nyaa', address='https://nyaa.si', type='public',
            timeout=10, interval=1, enabled=True, categories={}
        ))
        magnet_hex = '0123456789abcdef0123456789abcdef01234567'
        magnet_uri = f'magnet:?xt=urn:btih:{magnet_hex}&dn=Example'
        self.mock.search_xml = (
            '<rss><channel><item xmlns:t="http://torznab.com/schemas/2015/feed">'
            '<title>Example.Game.2025</title>'
            '<comments>https://nyaa.si/view/999?passkey=PASSCODE</comments>'
            f'<link>{magnet_uri.replace("&", "&amp;")}</link>'
            '<category>4050</category><size>1024</size>'
            '<t:attr name="seeders" value="10"/><t:attr name="peers" value="12"/>'
            '</item></channel></rss>'
        ).encode()
        res = self.call('pt/search', dict(siteId=pub['id'], searchId='mag1', query='Example'))
        row = res['rows'][0]
        self.assertEqual(row['siteType'], 'public')
        self.assertEqual(row['downloadType'], 'magnet')
        self.assertEqual(row['infoHash'], magnet_hex)
        self.assertEqual(row['category'], 'game')
        self.assertEqual(row['indexerCategory'], 'PC/Games')
        self.assertEqual(row['detailUrl'], 'https://nyaa.si/view/999')

        plan = self.call('pt/downloads/prepare', {'resultIds': [row['id']]})
        body = dict(id=row['id'], planId=plan['planId'], category='movie', savepath='/films',
                    autoTMM=False, paused=False, addToTopOfQueue=False)
        confirm_res = self.call('pt/downloads/confirm', body)
        self.assertEqual(confirm_res['hash'], magnet_hex)
        self.assertIn(b'name="urls"', self.mock.submits[0])
        self.assertIn(magnet_uri.encode(), self.mock.submits[0])

        # Public site must NOT write hash into protected.json
        pt_dir = Path(os.environ['DATA_DIR'], 'pt')
        protected_files = list(pt_dir.glob('protected-*.json'))
        self.assertEqual(protected_files, [])

        # Direct Jackett /dl/ redirect to magnet works; external HTTP redirect is rejected
        from scripts.pt.core import Context
        j = Jackett(dict(url=self.mock.url, apiKey='PASSCODE', proxy=''), dict(indexer='magnet-redirect', timeout=5, interval=1))
        kind, payload = j.download_torrent('/dl/magnet-redirect/foo', Context(dict(indexer='magnet-redirect', timeout=5, interval=1), 's'))
        self.assertEqual(kind, 'magnet')
        self.assertTrue(payload.startswith('magnet:?'))

        j_bad = Jackett(dict(url=self.mock.url, apiKey='PASSCODE', proxy=''), dict(indexer='bad-redirect', timeout=5, interval=1))
        with self.assertRaises(Error) as ctx:
            j_bad.download_torrent('/dl/bad-redirect/foo', Context(dict(indexer='bad-redirect', timeout=5, interval=1), 's'))
        self.assertEqual(str(ctx.exception), 'unsafeLink')


class Contracts(unittest.TestCase):
    def test_metadata_is_per_work_and_ambiguous_results_have_no_poster(self):
        movie = dict(category='movie', title='Example.2022.HEVC', tmdbId=None, imdbId=None)
        candidate = dict(id=123, title='Example', release_date='2022-04-01',
                         poster_path='/example.jpg', overview='Example overview')
        with patch.object(routes, 'fetch') as fetch:
            fetch.return_value = json.dumps({'results':[candidate]})
            info = routes.media(movie, 'zh-CN', 'test')
            self.assertEqual(info['poster'], 'example.jpg')
            self.assertEqual(info['overview'], 'Example overview')
            self.assertEqual(info, routes.media(dict(movie, title='Example (2022) AVC'), 'zh-CN', 'test'))
            self.assertEqual(fetch.call_count, 1)
            self.assertNotIn('HEVC', fetch.call_args.args[0])
            fetch.return_value = json.dumps({'results':[candidate, dict(candidate, id=124)]})
            self.assertEqual(routes.media(movie, 'en-US', 'test'), {})

    def test_protected_tasks_and_ordinary_tasks(self):
        raw = dict(torrents={'a':{'tracker':'PASSCODE'},'b':{'tracker':'public'}},trackers={'PASSCODE':['a']})
        data = redaction.redact(json.dumps(raw), ('sync/maindata', {'a'}))
        self.assertNotIn(b'PASSCODE', data)
        self.assertIn(b'public', data)
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory, 'protected.json')
            file.write_text('["a"]')
            self.assertEqual(redaction.policy(file, '/api/v2/torrents/export?hash=a', None)[0], 'deny')
            self.assertIsNone(redaction.policy(file, '/api/v2/torrents/export?hash=b', None))

    def test_matching(self):
        for name, expected in [(' Movie ', 'movie'), ('MOVIE', 'movie'), ('Movies', None),
                               ('TV', None), ('Movie/4K', None), ('', None), (None, None)]:
            self.assertEqual(match_category(name, ['movie','TV Shows']), expected)
        self.assertIsNone(match_category('MOVIE', ['movie','Movie']))
        self.assertEqual(match_category('Movie', ['movie','Movie']), 'Movie')

    def test_resolve_category(self):
        # originalCategory takes priority
        self.assertEqual(resolve_category(
            dict(originalCategory='Documentary', indexerCategory='电影/Movies', category='movie'),
            ['Documentary', '电影']), 'Documentary')
        # indexerCategory segments match uniquely
        self.assertEqual(resolve_category(
            dict(originalCategory=None, indexerCategory='电影/Movies', category='movie'),
            ['电影', '电视剧']), '电影')
        self.assertEqual(resolve_category(
            dict(originalCategory=None, indexerCategory='电影/Movies', category='movie'),
            ['Movies', 'TV']), 'Movies')
        # standard category alias fallback when originalCategory and indexerCategory are absent
        self.assertEqual(resolve_category(
            dict(originalCategory=None, indexerCategory=None, category='movie'),
            ['电影', '音乐']), '电影')
        self.assertEqual(resolve_category(
            dict(originalCategory=None, indexerCategory=None, category='movie'),
            ['Movies', 'Music']), 'Movies')
        # Ambiguous candidates must return None (never guess)
        self.assertIsNone(resolve_category(
            dict(originalCategory=None, indexerCategory='电影/Movies', category='movie'),
            ['电影', 'Movies']))
        self.assertIsNone(resolve_category(
            dict(originalCategory=None, indexerCategory=None, category='movie'),
            ['电影', 'Movies']))
        # 'other' never falsely matches
        self.assertIsNone(resolve_category(
            dict(originalCategory=None, indexerCategory=None, category='other'),
            ['电影', 'other']))

    def test_site_categories(self):
        for index, cat, kind in [('hdsky',401,'movie'), ('btschool',402,'other'),
                                 ('mteamtp',419,'movie'), ('haidan',403,'other')]:
            site = dict(id='1', name=index, categories={}, indexer=index, address='')
            data = ITEM.replace('100401',str(100000+cat)).replace('2000','5000' if kind=='other' else '2000')
            row = normalize(xml(data.encode()),site,{})
            self.assertIsNone(row['originalCategory'])
            self.assertEqual(row['category'], kind)
            self.assertEqual(row['originalCategoryId'], str(cat))

    def test_generic_indexer_categories_detail_url_and_base32_magnet(self):
        # Arbitrary indexer now extracts custom >=100000 categories too
        site = dict(id='g1', name='Audiences', indexer='audiences', address='https://audiences.me',
                    type='private', categories={'401': 'Movies'})
        data = ITEM.replace('100401', '100401')
        row = normalize(xml(data.encode()), site, {'100401': '电影/Movies'})
        self.assertEqual(row['originalCategoryId'], '401')
        self.assertEqual(row['originalCategory'], 'Movies')
        self.assertEqual(row['indexerCategory'], '电影/Movies')

        # Standard Torznab fallback for label and game classification
        pub_site = dict(id='p1', name='Nyaa', indexer='nyaasi', address='https://nyaa.si',
                        type='public', categories={})
        game_xml = (
            '<item><title>Game.ISO</title><link>https://example.invalid/dl</link>'
            '<category>1000</category><category>4050</category></item>'
        )
        grow = normalize(xml(game_xml.encode()), pub_site, {'1000': 'Console', '4050': 'PC/Games'})
        self.assertEqual(grow['category'], 'game')
        self.assertEqual(grow['indexerCategory'], 'PC/Games')
        self.assertEqual(resolve_category(grow, ['游戏', '电影']), '游戏')

        # Generic detail_url strips sensitive params and rejects cross-domain links
        self.assertEqual(
            detail_url(pub_site, 'https://nyaa.si/view/12345?passkey=SECRET&page=2&token=abc'),
            'https://nyaa.si/view/12345?page=2',
        )
        self.assertIsNone(detail_url(pub_site, 'https://other.invalid/view/12345'))

        # Base32 magnet hash decoding
        b32 = 'magnet:?xt=urn:btih:AERUKZ4QAYRQKBAJBIQKMDIQAUHQMBIJ'
        self.assertRegex(parse_magnet_hash(b32), r'^[0-9a-f]{40}$')

    def test_reject_invalid(self):
        for data in [b'<html>',b'de',TORRENT+b'x',TORRENT.replace(b'4:test',b'4:../a')]:
            with self.assertRaises(Error):
                torrent_hash(data)
        with self.assertRaises(Error):
            xml(b'<!DOCTYPE root><root/>')

    def test_download_timeout_has_minimum_floor(self):
        from scripts.pt import downloads
        seen = {}
        class FakeProvider:
            def download_torrent(self, link, ctx):
                seen['remaining'] = ctx.remaining()
                return TORRENT
        def fake_qb(endpoint, body=None, boundary=None):
            if endpoint.startswith('torrents/categories'):
                return json.dumps({'movie': {'savePath': '/films'}}).encode()
            if endpoint.startswith('torrents/info'):
                return json.dumps([]).encode()
            return b'Ok.'
        row = dict(id='r1', infoHash=None, originalCategory='movie')
        scope = ('s1', 'v1', 'p1')
        plan = downloads.prepare(fake_qb, scope, [row])
        site = dict(id='site1', indexer='mteamtp', timeout=10, interval=1)
        body = dict(planId=plan['planId'], id='r1', category='movie', savepath='/films',
                    autoTMM=False, paused=False, addToTopOfQueue=False)
        with tempfile.TemporaryDirectory() as tmp:
            downloads.confirm(fake_qb, scope, body, site, FakeProvider(), row, 'link', Path(tmp, 'p.json'), lambda: None)
        self.assertGreaterEqual(seen['remaining'], 55)
