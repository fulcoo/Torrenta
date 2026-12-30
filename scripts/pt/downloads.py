import hashlib
import json
import re
import threading
import time

from .core import Cache, Context, Error, read, require, token, write
from .providers import validate_magnet


def match_category(original, names):
    if not original or not original.strip():
        return None
    if original in names:
        return original
    matches = [v for v in names if v.strip().lower() == original.strip().lower()]
    return matches[0] if len(matches) == 1 else None


CATEGORY_ALIASES = {
    'movie': {'movie', 'movies', 'film', 'films', '电影'},
    'tv': {'tv', 'tv shows', 'tv show', 'series', '电视剧', '剧集'},
    'anime': {'anime', 'animation', '动漫', '动画'},
    'documentary': {'documentary', 'documentaries', 'doc', '纪录片'},
    'music': {'music', 'audio', '音乐'},
    'game': {'game', 'games', 'pc games', 'pc-games', 'console', '游戏'},
    'book': {'book', 'books', 'ebook', 'ebooks', '图书', '电子书', '书籍'},
    'software': {'software', 'app', 'apps', '软件'},
}


def resolve_category(row, names):
    matched = match_category(row.get('originalCategory'), names)
    if matched:
        return matched
    indexer_cat = (row.get('indexerCategory') or '').strip()
    if indexer_cat:
        matched = match_category(indexer_cat, names)
        if matched:
            return matched
        segments = [seg.strip() for seg in re.split(r'[/|()（）]+', indexer_cat) if seg.strip()]
        hits = {m for seg in segments if (m := match_category(seg, names))}
        if len(hits) == 1:
            return next(iter(hits))
    aliases = CATEGORY_ALIASES.get(row.get('category'))
    if aliases:
        hits = [v for v in names if v.strip().lower() in aliases]
        if len(hits) == 1:
            return hits[0]
    return None


def torrent_hash(data):
    """Validate bencode and hash the original info slice. Reject unsupported pure v2."""
    pos = count = 0
    digest = None

    def parse(depth):
        nonlocal pos, count, digest
        count += 1
        require(depth < 50 and count < 200000 and pos < len(data), 'badTorrent')
        tag = data[pos:pos+1]
        pos += 1
        if tag in (b'l', b'd'):
            result = [] if tag == b'l' else {}
            while data[pos:pos+1] != b'e':
                if tag == b'l':
                    result.append(parse(depth + 1))
                else:
                    key = parse(depth + 1)
                    require(isinstance(key, bytes) and key not in result, 'badTorrent')
                    start = pos
                    result[key] = parse(depth + 1)
                    if not depth and key == b'info':
                        digest = hashlib.sha1(data[start:pos]).hexdigest()
            pos += 1
            return result
        if tag == b'i':
            end = data.find(b'e', pos, pos + 22)
            require(end > pos and re.fullmatch(rb'-?(0|[1-9]\d*)', data[pos:end]), 'badTorrent')
            val = int(data[pos:end])
            pos = end + 1
            return val
        end = data.find(b':', pos, pos + 10)
        require(end >= pos and data[pos-1:end].isdigit(), 'badTorrent')
        size = int(data[pos-1:end])
        pos = end + 1 + size
        require(pos <= len(data), 'badTorrent')
        return data[end+1:pos]

    def safe(name):
        return isinstance(name, bytes) and name not in (b'', b'.', b'..') and not re.search(rb'[/\\:\x00]', name)

    root = parse(0)
    require(pos == len(data) and digest and isinstance(root[b'info'], dict), 'badTorrent')
    info = root[b'info']
    require(b'meta version' not in info, 'unsupported')
    require(safe(info.get(b'name')) and safe(info.get(b'name.utf-8', info[b'name'])), 'badTorrent')
    files = info.get(b'files', [info])
    require(isinstance(files, list) and files and (b'files' in info) != (b'length' in info), 'badTorrent')
    total = 0
    for file in files:
        require(isinstance(file, dict) and isinstance(file.get(b'length'), int) and file[b'length'] >= 0, 'badTorrent')
        total += file[b'length']
        if file is not info:
            for key in (b'path', b'path.utf-8'):
                parts = file.get(key, file.get(b'path'))
                require(isinstance(parts, list) and parts and all(map(safe, parts)), 'badTorrent')
    length = info.get(b'piece length')
    require(total and isinstance(length, int) and length > 0 and isinstance(info.get(b'pieces'), bytes)
            and len(info[b'pieces']) == ((total + length - 1) // length) * 20, 'badTorrent')
    return digest


def multipart(data, options):
    boundary = token()
    parts = []
    for k, value in options.items():
        require(isinstance(value, str) and not re.search(r'[\r\n\x00]', value))
        parts.append(('Content-Disposition: form-data; name="%s"\r\n\r\n%s' % (k, value)).encode())
    if data is not None:
        parts.append(b'Content-Disposition: form-data; name="torrents"; filename="resource.torrent"\r\n'
                     b'Content-Type: application/x-bittorrent\r\n\r\n' + data)
    sep = b'--' + boundary.encode()
    return b''.join(sep + b'\r\n' + p + b'\r\n' for p in parts) + sep + b'--\r\n', boundary


def categories(qb):
    cats = json.loads(qb('torrents/categories'))
    require(isinstance(cats, dict), 'qb')
    return {key: val.get('savePath', '') or '' for key, val in cats.items()}


def tasks(qb, digest=None):
    rows = json.loads(qb('torrents/info' + ('?hashes=' + digest if digest else '')))
    require(isinstance(rows, list), 'qb')
    return {row['hash'].lower(): row for row in rows}


plans, receipts = Cache(512), Cache(4096)
submit_lock = threading.Lock()
inflight = set()
guard = threading.Lock()
pending = Cache(2048)


def prepare(qb, scope, rows):
    cats = categories(qb)
    existing = tasks(qb)
    plan = token()
    plans.put((scope, plan), (cats, {r['id'] for r in rows}))
    return dict(planId=plan, categories=cats, items=[
        dict(id=row['id'], duplicate=row['infoHash'] in existing,
             matchedCategory=resolve_category(row, cats)) for row in rows])


def confirm(qb, scope, body, site, provider, row, link, protected, check):
    plan = plans.get((scope, body['planId']))
    require(plan and row['id'] in plan[1], 'expired')
    key = (scope, body['planId'], row['id'])
    with guard:
        previous = receipts.get(key)
        if previous:
            return previous
        require(key not in inflight, 'pending')
        inflight.add(key)
    try:
        category = body['category']
        require(category == '' or category in plan[0], 'changed')
        opts = {}
        for field in ('autoTMM', 'paused', 'addToTopOfQueue'):
            require(type(body[field]) is bool)
            opts[field] = json.dumps(body[field])
        opts['stopped'] = opts['paused']
        if category:
            opts['category'] = category
        if not body['autoTMM'] and body.get('savepath'):
            opts['savepath'] = body['savepath']
        require(categories(qb) == plan[0], 'changed')
        digest = row['infoHash']
        if digest and digest in tasks(qb, digest):
            return dict(status='duplicate', hash=digest)
        start = time.monotonic()
        budget = max(site['timeout'], 60)
        try:
            dl_site = dict(site, timeout=budget)
            downloaded = provider.download_torrent(link, Context(dl_site, scope))
        except Exception as exc:
            err = str(exc) if isinstance(exc, Error) else 'timeout' if isinstance(exc, TimeoutError) else type(exc).__name__
            print('[PT] download_confirm indexer=%s result=%s budget_s=%s elapsed_ms=%d' %
                  (site.get('indexer', ''), err, budget, (time.monotonic() - start) * 1000), flush=True)
            raise
        if isinstance(downloaded, tuple):
            dl_kind, dl_payload = downloaded
        else:
            dl_kind, dl_payload = 'torrent', downloaded
        if dl_kind == 'magnet':
            magnet_uri, actual = validate_magnet(dl_payload)
            require(not digest or actual == digest, 'badTorrent')
            opts['urls'] = magnet_uri
            payload, boundary = multipart(None, opts)
        else:
            actual = torrent_hash(dl_payload)
            require(not digest or actual == digest, 'badTorrent')
            payload, boundary = multipart(dl_payload, opts)
        is_public = (site.get('type') or 'private') == 'public'
        with submit_lock:
            check()
            require(categories(qb) == plan[0], 'changed')
            if actual in tasks(qb, actual):
                return dict(status='duplicate', hash=actual)
            require(not pending.get((protected, actual)), 'pending')
            if not is_public:
                hashes = set(read(protected, []))
                hashes.add(actual)
                write(protected, sorted(hashes))
            receipt = dict(status='pending', hash=actual)
            receipts.put(key, receipt, 1800)
            pending.put((protected, actual), True, 300)
            try:
                response = qb('torrents/add', payload, boundary)
            except (OSError, Error):
                # The remote may have accepted the upload before the connection failed.
                return receipt
            if response.strip().lower().startswith(b'fail'):
                receipt['status'] = 'failed'
                return receipt
        for wait in (0.1, 0.3, 0.7, 1.5):
            time.sleep(wait)
            try:
                added = tasks(qb, actual).get(actual)
            except (OSError, Error, ValueError):
                return receipt
            if added:
                receipt.update(status='added', category=added.get('category'), path=added.get('save_path'))
                break
        return receipt
    finally:
        with guard:
            inflight.discard(key)
