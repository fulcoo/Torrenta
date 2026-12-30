import hashlib
import hmac
import secrets
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from .core import Cache, Context, Error, MAX_SITES, address, cancelled, integration, read, require, site_config, site_view, token, write
from .downloads import confirm, prepare, receipts, tasks
from .providers import Jackett, fetch, providers

lock = threading.RLock()
request_secret = secrets.token_bytes(32)
search_cache, results = Cache(64), Cache(10000)
media_cache, posters = Cache(1000), Cache(200)
media_slots = threading.BoundedSemaphore(3)


def target_file(root, target):
    return Path(root) / 'pt' / ('protected-' + hashlib.sha256(target.encode()).hexdigest() + '.json')


def media(row, lang, auth):
    require(auth and row['category'] in ('movie', 'tv'), 'configuration')
    kind = row['category']
    title = re.sub(r'[._]+', ' ', row['title'])
    year = re.search(r'(?<=[\s([（【])(?:19|20)\d{2}(?!\d)', title)
    name = title[:year.start()].strip(' [(-\uff08\u3010') if year else ''
    imdb = row['imdbId']
    tid = row['tmdbId']
    if not (tid or imdb or name):
        return {}
    key = (kind, lang, tid or imdb or (name.casefold(), year[0]))
    cached = media_cache.get(key)
    if cached is not None:
        return cached
    params = dict(language=lang)
    if tid:
        path = kind + '/' + tid
    elif imdb:
        path = 'find/' + imdb
        params['external_source'] = 'imdb_id'
    else:
        path = 'search/' + kind
        params['query'] = name
        params['year' if kind == 'movie' else 'first_air_date_year'] = year[0]
    with media_slots:
        raw = json.loads(fetch('https://api.themoviedb.org/3/' + path + '?' + urlencode(params),
                               lambda: 5, 2 << 20, {'Authorization': 'Bearer ' + auth}))
    choices = [raw] if tid else raw.get(kind + '_results' if imdb else 'results', [])
    if not tid and not imdb:
        choices = [c for c in choices if name.casefold() in
                   [(c.get(k) or '').casefold() for k in ('title', 'original_title', 'name', 'original_name')]
                   and (c.get('release_date') or c.get('first_air_date') or '')[:4] == year[0]]
    data = {}
    if len(choices) == 1:
        choice = choices[0]
        poster = choice.get('poster_path') or ''
        data = dict(title=choice.get('title') or choice.get('name'), overview=choice.get('overview'),
                    year=(choice.get('release_date') or choice.get('first_air_date') or '')[:4],
                    tmdbId=str(choice['id']))
        if re.fullmatch(r'/[\w-]+\.jpg', poster):
            data['poster'] = poster[1:]
    media_cache.put(key, data, 3600)
    return data


def handle(handler, root, target):
    status, mime = 200, 'application/json'
    proof = ''
    try:
        path = handler.get_app_path(handler.path).partition('?')[0][8:]
        method = handler.command
        username = handler.get_user_identity()
        require(username['userType'] != 'ip_client', 'identity')
        owner = hashlib.sha256((username['userType'] + ':' + username['userName']).encode()).hexdigest()
        session = (owner, getattr(handler, 'session_token', ''))
        proof = hmac.new(request_secret, json.dumps(session).encode(), 'sha256').hexdigest()
        body = {}
        if method != 'GET':
            marker = handler.headers.get('X-Torrenta', '')
            verified = hmac.compare_digest(marker.encode(), proof.encode())
            require(verified or marker == 'pt', 'requestOrigin')
            require(handler.headers.get_content_type() == 'application/json', 'requestBody')
            origin = handler.headers.get('Origin')
            # A gateway can replace Host. Require a same-origin response token in that case.
            if origin and not verified:
                expected = handler.headers.get('X-Forwarded-Host') if handler.gateway else None
                require(urlsplit(origin).netloc.lower() == (expected or handler.headers['Host']).lower(), 'requestOrigin')
            size = int(handler.headers.get('Content-Length', 0))
            require(0 < size <= 131072, 'requestBody')
            body = json.loads(handler.rfile.read(size))
            require(isinstance(body, dict))
        folder = Path(root, 'pt').resolve()
        for web in (handler.directory, os.getenv('TORRENTA_DIRECT_WEB_ROOT')):
            if web:
                require(Path(web).resolve() not in (folder, *folder.parents), 'configuration')
        answer = dispatch(folder / (owner + '.json'), session, method, path, body,
                          handler.pt_qb, target_file(root, target))
        if isinstance(answer, bytes):
            mime, payload = 'image/jpeg', answer
        else:
            payload = json.dumps(answer, allow_nan=False).encode()
    except Exception as exc:
        status = 400 if isinstance(exc, (Error, ValueError, KeyError, TypeError)) else 502
        code = str(exc) if isinstance(exc, Error) else 'timeout' if isinstance(exc, TimeoutError) else 'failed'
        payload = json.dumps(dict(error=code)).encode()
    handler.send_response(status)
    if status == 200 and handler.command == 'GET':
        handler.send_header('X-Torrenta', proof)
    handler.send_header('Content-Type', mime)
    handler.send_header('Content-Length', str(len(payload)))
    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.send_header('Cache-Control', 'private, no-store')
    handler.end_headers()
    handler.wfile.write(payload)


def dispatch(file, session, method, path, body, qb, protected):
    with lock:
        cfg = read(file, {'sites': {}, 'version': ''})
        conn = integration(cfg)
        sites = cfg['sites']
        scope = (session, cfg['version'], protected)
        if method == 'GET':
            if path == 'capabilities':
                return dict(pt=True, media=bool(conn['tmdb']), configured=bool(conn['url'] and conn['apiKey']))
            if path == 'sites':
                return [site_view(s) for s in sites.values()]
            if path == 'integrations':
                return dict(version=cfg['version'], url=conn['url'], hasKey=bool(conn['apiKey']), hasTmdb=bool(conn['tmdb']),
                            fixed=bool(os.getenv('JACKETT_URL')), managed=conn['managed'], proxy=bool(conn['proxy']))
        if path == 'integrations' and method in ('PUT', 'POST'):
            try:
                url = address(body['url']) if body['url'] else ''
            except (Error, ValueError):
                raise Error('invalidUrl')
            require(not os.getenv('JACKETT_URL') or url == conn['url'], 'configuration')
            if url != cfg.get('url'):
                cfg.pop('apiKey', None)
            cfg['url'] = url
            for field in ('apiKey', 'tmdb'):
                if body.get(field):
                    require(isinstance(body[field], str) and len(body[field]) <= 4096)
                    cfg[field] = body[field].strip()
                elif body.get('clear' + field):
                    cfg.pop(field, None)
            saved = dict(cfg, version=token())
            write(file, saved)
            require(read(file, {}) == saved, 'saveUnverified')
            return dict(ok=True, version=saved['version'])
        if method == 'POST' and path == 'sites/bulk':
            action = body.get('action')
            ids = body.get('ids')
            require(action in ('enable', 'disable', 'delete'))
            require(isinstance(ids, list) and 0 < len(ids) <= MAX_SITES and all(isinstance(i, str) for i in ids))
            affected = 0
            for key in ids:
                if key not in sites:
                    continue
                if action == 'delete':
                    del sites[key]
                    affected += 1
                else:
                    enabled = action == 'enable'
                    if sites[key].get('enabled') is not enabled:
                        sites[key] = dict(sites[key], enabled=enabled)
                        affected += 1
            if affected:
                write(file, dict(cfg, version=token()))
            return dict(ok=True, affected=affected, sites=[site_view(s) for s in sites.values()])
        if (method == 'POST' and path == 'sites') or (method in ('PUT', 'DELETE') and path.startswith('sites/')):
            key = token() if method == 'POST' else path.split('/')[1]
            require(method == 'POST' or key in sites)
            if key in sites and method == 'PUT':
                require(sites[key]['indexer'] == body['indexer'])
            if method == 'DELETE':
                del sites[key]
            else:
                require(key in sites or len(sites) < MAX_SITES)
                sites[key] = site_config(body, sites, key)
            write(file, dict(cfg, version=token()))
            return dict(ok=True, id=key)

    def check():
        require(read(file, {}).get('version') == cfg['version'], 'changed')

    def lookup(rid):
        entry = results.get((scope, rid))
        require(entry, 'expired')
        return entry

    if method == 'GET' and path.startswith('posters/'):
        poster = path.split('/')[1]
        require(re.fullmatch(r'[\w-]+\.jpg', poster) and posters.get((session, poster)))
        data = posters.get(poster)
        if not data:
            with media_slots:
                data = fetch('https://image.tmdb.org/t/p/w185/' + poster, lambda: 5, 1 << 20)
            require(data.startswith(b'\xff\xd8'))
            posters.put(poster, data, 3600)
        return data
    require(method == 'POST')
    if path in ('jackett/discover', 'jackett/test', 'jackett/sync'):
        site = dict(indexer='all', timeout=15, interval=1)
        start = time.monotonic()
        outcome = 'ok'
        try:
            require(conn['url'] and conn['apiKey'], 'configuration')
            require(not re.search(r'\s|://|apikey=', conn['apiKey'], re.I), 'jackettFormat')
            found = Jackett(conn, site).discover(Context(site, session))
            if path == 'jackett/discover':
                return found
            if path == 'jackett/test':
                return dict(count=len(found))
            with lock:
                latest_cfg = read(file, {'sites': {}, 'version': ''})
                latest_sites = latest_cfg['sites']
                by_indexer = {s['indexer'].lower(): k for k, s in latest_sites.items()}
                seen = set()
                created = 0
                updated = 0
                skipped = 0
                failed = []
                changed = False
                for item in found:
                    indexer = (item.get('indexer') or '').strip()
                    name = (item.get('name') or indexer).strip()[:80]
                    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}', indexer) or '..' in indexer or indexer.lower() == 'all':
                        if indexer:
                            failed.append(dict(indexer=indexer, name=name or indexer))
                        continue
                    existing_key = by_indexer.get(indexer.lower())
                    if existing_key is not None:
                        seen.add(existing_key)
                        cur = dict(latest_sites[existing_key])
                        mod = False
                        if cur.get('missingInJackett'):
                            cur['missingInJackett'] = False
                            mod = True
                        if not cur.get('address') and item.get('address'):
                            cur['address'] = item['address']
                            mod = True
                        if 'type' not in cur or not cur.get('type'):
                            cur['type'] = item.get('type') or 'private'
                            mod = True
                        if mod:
                            latest_sites[existing_key] = cur
                            updated += 1
                            changed = True
                        else:
                            skipped += 1
                        continue
                    if len(latest_sites) >= MAX_SITES:
                        failed.append(dict(indexer=indexer, name=name or indexer))
                        continue
                    try:
                        new_key = token()
                        latest_sites[new_key] = site_config(dict(
                            indexer=indexer,
                            name=name or indexer,
                            address=item.get('address') or '',
                            type=item.get('type') or 'private',
                            timeout=15,
                            interval=2,
                            enabled=True,
                            categories={},
                            missingInJackett=False,
                        ), latest_sites, new_key)
                        by_indexer[indexer.lower()] = new_key
                        seen.add(new_key)
                        created += 1
                        changed = True
                    except (Error, ValueError, KeyError, TypeError):
                        failed.append(dict(indexer=indexer, name=name or indexer))
                missing_count = 0
                for k, cur in list(latest_sites.items()):
                    if k not in seen:
                        missing_count += 1
                        if not cur.get('missingInJackett'):
                            latest_sites[k] = dict(cur, missingInJackett=True)
                            changed = True
                if changed:
                    write(file, dict(latest_cfg, sites=latest_sites, version=token()))
                return dict(
                    total=len(found),
                    created=created,
                    updated=updated,
                    skipped=skipped,
                    missing=missing_count,
                    failed=failed,
                    sites=[site_view(s) for s in latest_sites.values()],
                )
        except Error as exc:
            outcome = str(exc)
            raise
        except TimeoutError:
            outcome = 'timeout'
            raise
        except Exception:
            outcome = 'unavailable'
            raise Error(outcome)
        finally:
            print('[PT] Jackett indexers result=%s managed=%s proxy=%s elapsed_ms=%d' %
                  (outcome, conn['managed'], bool(conn['proxy']), (time.monotonic()-start)*1000), flush=True)
    if path == 'search/cancel':
        cancelled.put((session, body['searchId']), True)
        return dict(ok=True)
    if path == 'downloads/prepare':
        ids = body['resultIds']
        require(0 < len(ids) <= 200)
        return prepare(qb, scope, [lookup(i)[0] for i in ids])
    if path == 'downloads/status':
        receipt = receipts.get((scope, body['planId'], body['id']))
        require(receipt, 'expired')
        if receipt['status'] == 'pending' and receipt['hash'] in tasks(qb, receipt['hash']):
            receipt['status'] = 'added'
        return receipt
    if path in ('downloads/confirm', 'detail', 'media'):
        row, link = lookup(body['id'])
        site = site_view(sites[row['siteId']])
        provider = providers[site['provider']](conn, site)
        if path == 'downloads/confirm':
            return confirm(qb, scope, body, site, provider, row, link, protected, check)
        if path == 'detail':
            return provider.get_torrent_detail(row)
        details = media(row, 'zh-CN' if body.get('locale') == 'zh' else 'en-US', conn['tmdb'])
        if details.get('poster'):
            posters.put((session, details['poster']), True, 3600)
        return details
    if path.startswith('sites/') and path.endswith('/test'):
        site = site_view(sites[path.split('/')[1]])
        return providers[site['provider']](conn, site).test_connection(Context(site, session))
    require(path == 'search')
    site = site_view(sites[body['siteId']])
    require(site['enabled'])
    query = body['query'].strip()
    require(0 < len(query) <= 200 and re.fullmatch(r'[\w-]{1,100}', body['searchId']))
    ctx = Context(site, session, body['searchId'])
    ctx.remaining()
    key = (scope, site['id'], query)
    hit = None if body.get('refresh') else search_cache.get(key)
    if hit is None:
        provider = providers[site['provider']](conn, site)
        items, partial = provider.search(query, ctx, bool(body.get('refresh')))
        ctx.remaining()
        check()
        search_cache.put(key, (items, partial))
    else:
        items, partial = hit
    rows = []
    for item, link in items:
        row = dict(item, id=token())
        results.put((scope, row['id']), (row, link), 1800)
        rows.append(row)
    return dict(rows=rows, cached=hit is not None, partial=partial)
