"""Filter qB responses for tasks added through the private download flow."""
import json
from urllib.parse import parse_qs, urlsplit

from .core import read


def policy(file, path, body):
    url = urlsplit(path)
    endpoint = url.path.rstrip('/').lower().split('/api/v2/')[-1]
    hashes = set(read(file, []))
    if not hashes:
        return None
    if endpoint in ('torrents/info', 'sync/maindata'):
        return endpoint, hashes
    if endpoint == 'log/main':
        return endpoint, hashes
    if endpoint not in ('torrents/trackers', 'torrents/properties', 'torrents/webseeds',
                        'torrents/export', 'torrents/addtrackers', 'torrents/removetrackers',
                        'torrents/edittracker'):
        return None
    params = parse_qs(url.query + '&' + (body or b'').decode(errors='replace'))
    if any(v.lower() in hashes for v in params.get('hash', [])):
        if endpoint not in ('torrents/trackers', 'torrents/properties', 'torrents/webseeds'):
            return 'deny', hashes
        return endpoint, hashes


def redact(data, policy):
    endpoint, hashes = policy
    obj = json.loads(data)
    if endpoint == 'log/main':
        for entry in obj:
            message = entry.get('message', '').lower()
            if any(s in message for s in ('://', 'passkey', 'apikey', 'magnet:')):
                entry['message'] = '[Private]'
    elif endpoint == 'torrents/trackers':
        for tracker in obj:
            tracker.update(url='[Private]', msg='')
    elif endpoint == 'torrents/properties':
        obj.update(comment='', created_by='')
    elif endpoint == 'torrents/webseeds':
        obj = []
    else:
        rows = ((r.get('hash', ''), r) for r in obj) if isinstance(obj, list) else obj.get('torrents', {}).items()
        for key, row in rows:
            if key.lower() in hashes:
                row.update(tracker='', magnet_uri='', comment='', ptProtected=True)
        if isinstance(obj, dict):
            # Sync tracker keys themselves are announce URLs.
            for field in ('trackers', 'trackers_removed'):
                obj.pop(field, None)
    return json.dumps(obj).encode()
