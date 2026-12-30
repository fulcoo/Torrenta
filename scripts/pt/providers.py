"""Jackett Torznab adapter. Raw links and upstream errors stay here."""
import base64
import re
import socket
import time
import xml.etree.ElementTree as ET
from http.client import HTTPConnection, HTTPSConnection, RemoteDisconnected
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPHandler, HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .core import Cache, Error, SITE_TYPES, address, require


class TrackerProvider(Protocol):
    def search(self, query, ctx, refresh=False): ...
    def download_torrent(self, link, ctx): ...
    def get_torrent_detail(self, row): ...
    def test_connection(self, ctx): ...
    def get_capabilities(self, ctx): ...


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class TimedConnection:
    def connect(self):
        budget = self.timeout
        self.timeout = min(10, budget)
        start = time.monotonic()
        try:
            super().connect()
        finally:
            self.timeout = budget
        self.sock.settimeout(max(0.01, budget - (time.monotonic() - start)))


class Plain(TimedConnection, HTTPConnection):
    pass


class Secure(TimedConnection, HTTPSConnection):
    pass


class Transport(HTTPHandler, HTTPSHandler):
    def http_open(self, req):
        return self.do_open(Plain, req)

    def https_open(self, req):
        return self.do_open(Secure, req)


SENSITIVE_QUERY_KEYS = {
    'passkey', 'apikey', 'api_key', 'authkey', 'torrent_pass', 'token',
    'key', 'secret', 'sign', 'uid', 'hash', 'jackett_apikey', 'pass',
    'auth', 'session', 'sid', 'cookie',
}


def parse_magnet_hash(uri):
    if not isinstance(uri, str) or len(uri) > 8192 or re.search(r'[\s\x00]', uri):
        return None
    if not uri.lower().startswith('magnet:?'):
        return None
    for xt in parse_qs(urlsplit(uri).query).get('xt', []):
        hex_match = re.fullmatch(r'urn:btih:([a-fA-F0-9]{40})', xt, re.I)
        if hex_match:
            return hex_match[1].lower()
        b32_match = re.fullmatch(r'urn:btih:([A-Za-z2-7]{32})', xt, re.I)
        if b32_match:
            try:
                return base64.b32decode(b32_match[1].upper()).hex()
            except ValueError:
                return None
    return None


def validate_magnet(uri):
    digest = parse_magnet_hash(uri)
    require(digest, 'unsafeLink')
    return uri, digest


def fetch(url, remaining, limit, headers=None, proxy='', diagnostic=False, allow_magnet_redirect=False):
    opener = build_opener(Transport(), NoRedirect(), ProxyHandler({'http': proxy, 'https': proxy} if proxy else {}))
    try:
        with opener.open(Request(url, headers=headers or {}), timeout=remaining()) as response:
            data = bytearray()
            while True:
                remaining()
                chunk = response.read1(65536)
                if not chunk:
                    return bytes(data)
                data.extend(chunk)
                require(len(data) <= limit, 'tooLarge')
    except HTTPError as exc:
        if allow_magnet_redirect and exc.code in (301, 302, 303, 307, 308):
            location = (exc.headers.get('Location') or '').strip()
            exc.close()
            if location.lower().startswith('magnet:?'):
                uri, _ = validate_magnet(location)
                return ('magnet', uri)
            raise Error('unsafeLink')
        hint = exc.read(4096)
        exc.close()
        if diagnostic:
            if exc.code == 401 and re.search(rb'invalid api key|code=["\x27]100["\x27]', hint, re.I):
                raise Error('jackettKey')
            raise Error('jackettHttp' + str(exc.code))
        if exc.code in (401, 403):
            raise Error('auth')
        if exc.code == 429:
            raise Error('rate')
        if re.search(rb'authenticat|captcha|login failed|invalid cookie', hint, re.I):
            raise Error('auth')
        raise Error('upstream')
    except RemoteDisconnected:
        raise Error('jackettClosed' if diagnostic else 'unavailable')
    except TimeoutError:
        raise Error('timeout')
    except URLError as exc:
        if diagnostic and isinstance(exc.reason, ConnectionRefusedError):
            raise Error('jackettRefused')
        if diagnostic and isinstance(exc.reason, socket.gaierror):
            raise Error('jackettDns')
        raise Error('timeout' if isinstance(exc.reason, socket.timeout) else 'unavailable')


def xml(data):
    require(not re.search(rb'<!\s*(?:DOCTYPE|ENTITY)', data, re.I) and b'\0' not in data, 'invalidFeed')
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise Error('invalidFeed')
    if root.tag == 'error':
        desc = root.get('description', '')
        if root.get('code') in ('100', '101', '102') or re.search('login|auth|cookie|captcha|登录', desc, re.I):
            raise Error('auth')
        raise Error('upstream')
    return root


def number(value, cast=int):
    try:
        n = cast(value)
        if 0 <= n <= 2**53:
            return n
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def clean(value):
    return re.sub(r'(?i)(?:https?://|magnet:|(?:passkey|api[-_]?key|token)\s*=)\S+', '',
                  re.sub('<[^>]*>', '', value or '')).strip()[:500]


def classify(index, original, ids):
    # Standard TV also covers anime, documentaries, sports and some non-TV items.
    excluded = {'hdsky': ('403', '414', '415', '410'), 'haidan': ('403',),
                'btschool': ('402', '412'), 'mteamtp': ('451',)}
    if original in excluded.get(index, ()):
        return 'other'
    for code, category in [(5070, 'anime'), (5080, 'documentary'), (5060, 'other'), (4050, 'game')]:
        if code in ids:
            return category
    families = {i // 1000 for i in ids if 1000 <= i < 10000}
    return {1: 'game', 2: 'movie', 5: 'tv', 3: 'music', 4: 'software', 7: 'book'}.get(
        next(iter(families)) if len(families) == 1 else None, 'other')


def detail_url(site, link):
    if not isinstance(link, str):
        return None
    link = link.strip()
    if not link or re.search(r'[\s\\\x00]', link):
        return None
    u = urlsplit(link)
    base = site.get('address') or {'mteamtp': 'https://kp.m-team.cc', 'hdsky': 'https://hdsky.me',
        'btschool': 'https://pt.btschool.club', 'haidan': 'https://www.haidan.cc'}.get(site['indexer'])
    if not base:
        return None
    match = re.fullmatch(r'/detail/(\d+)', u.path)
    if match:
        return base + '/detail/' + match[1]
    tid = parse_qs(u.query).get('id', [''])[0]
    if u.path == '/details.php' and tid.isdigit():
        return base + '/details.php?id=' + tid
    if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password or '..' in u.path:
        return None
    b = urlsplit(base)
    u_host = u.hostname.lower().removeprefix('www.')
    b_host = (b.hostname or '').lower().removeprefix('www.')
    if not b_host or '.' not in b_host:
        return None
    if not (u_host == b_host or u_host.endswith('.' + b_host) or b_host.endswith('.' + u_host)):
        return None
    safe_pairs = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=False)
                  if k.lower() not in SENSITIVE_QUERY_KEYS]
    safe_query = urlencode(safe_pairs, doseq=True)
    return urlunsplit((u.scheme, u.netloc, u.path, safe_query, ''))


def extract_download_link(item):
    raw_link = (item.findtext('link') or '').strip()
    enclosure = item.find('enclosure')
    enc_url = (enclosure.get('url') or '').strip() if enclosure is not None else ''
    magnet_attr = ''
    for a in item.findall('{*}attr'):
        if a.get('name') == 'magneturl' and a.get('value'):
            magnet_attr = a.get('value').strip()
            break
    if raw_link and (raw_link.lower().startswith(('magnet:?', 'http://', 'https://')) or raw_link.startswith('/')):
        return raw_link
    if magnet_attr and magnet_attr.lower().startswith('magnet:?'):
        return magnet_attr
    if raw_link:
        return raw_link
    if enc_url:
        return enc_url
    return magnet_attr


def normalize(item, site, labels):
    attrs = {a.get('name'): a.get('value') for a in item.findall('{*}attr')}
    ids = {int(v) for v in item.findall('category') for v in [v.text or ''] if re.fullmatch(r'\d{1,8}', v)}
    ids.update(int(a.get('value')) for a in item.findall('{*}attr')
               if a.get('name') == 'category' and re.fullmatch(r'\d{1,8}', a.get('value', '')))
    custom = [v for v in ids if v >= 100000]
    original = str(custom[0] - 100000) if len(custom) == 1 else None
    label = labels.get(str(custom[0])) if len(custom) == 1 else None
    if not label:
        std_ids = sorted([v for v in ids if 1000 <= v < 10000], key=lambda x: (x % 1000 == 0, x))
        for sid in std_ids:
            if labels.get(str(sid)):
                label = labels[str(sid)]
                break
    name = site['categories'].get(original) if original else None
    if not name and len(custom) == 1:
        name = site['categories'].get(str(custom[0]))
    title = clean(item.findtext('title'))
    seeds, peers = number(attrs.get('seeders')), number(attrs.get('peers'))
    download_link = extract_download_link(item)
    raw_info = attrs.get('infohash') or ''
    if re.fullmatch(r'[a-fA-F0-9]{40}([a-fA-F0-9]{24})?', raw_info):
        info = raw_info.lower()
    else:
        info = parse_magnet_hash(download_link) or parse_magnet_hash(attrs.get('magneturl') or '')
    date = None
    try:
        date = int(parsedate_to_datetime(item.findtext('pubDate', '')).astimezone(timezone.utc).timestamp())
    except (ValueError, TypeError, OverflowError):
        pass

    def find(pattern):
        match = re.search(pattern, title, re.I)
        return match[0].upper() if match else None

    def identifier(field, pattern=r'\d{1,12}'):
        val = attrs.get(field) or ''
        return val if re.fullmatch(pattern, val) else None

    return dict(siteId=site['id'], siteName=site['name'], siteType=site.get('type') or 'private',
                downloadType='magnet' if download_link.lower().startswith('magnet:?') else 'torrent',
                title=title, subtitle=clean(item.findtext('description')), originalCategoryId=original,
                indexerCategory=label, originalCategory=name, category=classify(site['indexer'], original, ids),
                size=number(item.findtext('size')), publishTime=date, seeders=seeds,
                leechers=peers-seeds if peers is not None and seeds is not None and peers >= seeds else None,
                completed=number(item.findtext('grabs') or attrs.get('grabs')),
                downloadFactor=number(attrs.get('downloadvolumefactor'), float),
                uploadFactor=number(attrs.get('uploadvolumefactor'), float),
                promotionExpireTime=number(attrs.get('promotionexpiretime')),
                resolution=find(r'\b(?:4320|2160|1080|720|576|480)[ip]\b|\b[48]K\b'),
                videoCodec=find(r'\b(?:[hx]\.?26[45]|HEVC|AVC|AV1|VP9)\b'),
                source=find(r'\b(?:REMUX|UHD[- .]?BluRay|Blu[- .]?Ray|WEB[- .]?DL|WEBRip|HDTV|BDRip|DVD)\b'),
                imdbId=identifier('imdbid', r'tt\d{5,12}'), tmdbId=identifier('tmdbid'),
                doubanId=identifier('doubanid'), fetchedAt=int(time.time()),
                infoHash=info,
                detailUrl=detail_url(site, item.findtext('comments') or item.findtext('guid', '')))


caps_cache = Cache(128)


class Jackett:
    def __init__(self, connection, site):
        self.url, self.key = connection['url'], connection['apiKey']
        self.proxy = connection['proxy']
        self.index = site['indexer']
        self.site = site
        require(self.url and self.key, 'configuration')

    def query(self, ctx, params):
        path = '/api/v2.0/indexers/' + self.index + '/results/torznab/api?'
        url = self.url + path + urlencode(dict(params, apikey=self.key))
        def request():
            discovery = params['t'] == 'indexers'
            data = fetch(url, ctx.remaining, 5 << 20, proxy=self.proxy,
                         headers={'User-Agent': 'Torrenta/Jackett', 'Accept': 'application/rss+xml, application/xml, text/xml, */*'},
                         diagnostic=discovery)
            if discovery:
                if re.search(rb'<(?:html|!doctype html)\b', data[:1024], re.I):
                    raise Error('jackettHtml')
                if re.search(rb'<error\b[^>]*code=["\x27]100["\x27]', data[:1024], re.I):
                    raise Error('jackettKey')
            return xml(data)
        return ctx.run(request)

    def discover(self, ctx):
        root = self.query(ctx, dict(t='indexers', configured='true'))
        require(root.tag == 'indexers', 'invalidFeed')
        discovered = []
        for i in root.findall('indexer'):
            indexer_id = (i.get('id') or '').strip()
            if not indexer_id:
                continue
            raw_type = (i.findtext('type') or i.get('type') or '').strip().lower()
            site_type = raw_type if raw_type in SITE_TYPES else 'private'
            raw_link = (i.findtext('link') or '').strip()
            site_addr = ''
            if raw_link:
                try:
                    site_addr = address(raw_link)
                except Error:
                    site_addr = ''
            discovered.append(dict(
                indexer=indexer_id,
                name=clean(i.findtext('title') or indexer_id) or indexer_id[:80],
                address=site_addr,
                type=site_type,
                language=clean(i.findtext('language') or ''),
            ))
        return discovered

    def _caps_info(self, ctx):
        key = (self.url, self.key, self.index)
        info = caps_cache.get(key)
        if info is None:
            root = self.query(ctx, dict(t='caps'))
            require(root.tag == 'caps', 'invalidFeed')
            caps = {c.get('id'): clean(c.get('name')) for c in root.findall('.//categories//*') if c.get('id')}
            imdb_search = False
            for ms in root.findall('.//searching/movie-search'):
                avail = (ms.get('available') or '').strip().lower()
                supported = [p.strip().lower() for p in (ms.get('supportedParams') or '').split(',')]
                if avail in ('yes', 'true', '1') and 'imdbid' in supported:
                    imdb_search = True
                    break
            info = dict(categories=caps, imdbSearch=imdb_search)
            caps_cache.put(key, info, 3600)
        return info

    def get_capabilities(self, ctx):
        return self._caps_info(ctx)['categories']

    def search(self, query, ctx, refresh=False):
        caps_info = self._caps_info(ctx)
        caps = caps_info['categories']
        params = dict(t='search', q=query)
        if re.fullmatch(r'tt\d{5,12}', query) and caps_info['imdbSearch']:
            params = dict(t='movie', imdbid=query)
        if refresh:
            params['cache'] = 'false'
        try:
            root = self.query(ctx, params)
        except Error as exc:
            if str(exc) != 'unavailable' or ctx.remaining() < 3:
                raise
            root = self.query(ctx, params)
        require(root.find('channel') is not None, 'invalidFeed')
        items = root.findall('channel/item')
        rows = [(normalize(i, self.site, caps), extract_download_link(i)) for i in items[:500]]
        return rows, len(items) > 500 or self.index == 'haidan'

    def test_connection(self, ctx):
        self.search('test', ctx, True)
        return dict(ok=True, categories=self.get_capabilities(ctx))

    def get_torrent_detail(self, row):
        return row

    def download_torrent(self, link, ctx):
        link = (link or '').strip()
        if link.lower().startswith('magnet:?'):
            uri, _ = validate_magnet(link)
            return ('magnet', uri)
        target = urlsplit(urljoin(self.url + '/', link))
        base = urlsplit(self.url)
        dl_prefix = base.path + '/dl/' + self.index + '/'
        dl_prefix_quoted = base.path + '/dl/' + quote(self.index, safe='-_.') + '/'
        require((base.scheme, base.netloc) == (target.scheme, target.netloc)
                and (target.path.startswith(dl_prefix) or target.path.startswith(dl_prefix_quoted))
                and not re.search(r'\.\.|%2e|%2f|%5c|\\', target.path, re.I), 'unsafeLink')
        result = ctx.run(lambda: fetch(
            target.geturl(), ctx.remaining, 10 << 20, proxy=self.proxy,
            headers={'User-Agent': 'Torrenta/Jackett', 'Accept': 'application/x-bittorrent, */*'},
            allow_magnet_redirect=True,
        ))
        if isinstance(result, tuple):
            return result
        return ('torrent', result)


providers = {'jackett': Jackett}
