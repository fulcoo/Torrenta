import json
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit


class Error(Exception):
    """Only fixed error codes may be returned to clients."""


def require(ok, code='invalid'):
    if not ok:
        raise Error(code)


def token():
    return secrets.token_urlsafe(18)


class Cache:
    def __init__(self, capacity):
        self.data = OrderedDict()
        self.capacity = capacity
        self.lock = threading.Lock()

    def put(self, key, value, ttl=300):
        with self.lock:
            self.data[key] = (time.monotonic() + ttl, value)
            self.data.move_to_end(key)
            while len(self.data) > self.capacity:
                self.data.popitem(last=False)

    def get(self, key):
        with self.lock:
            if key in self.data:
                expiry, value = self.data[key]
                if time.monotonic() < expiry:
                    self.data.move_to_end(key)
                    return value
                del self.data[key]


def read(path, fallback):
    try:
        return json.loads(path.read_text(encoding='utf8'))
    except FileNotFoundError:
        return fallback


def write(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix('.' + token())
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
        json.dump(obj, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def secret(name):
    file = os.getenv(name + '_FILE')
    return Path(file).read_text().strip() if file else os.getenv(name, '')


def address(value):
    value = value.strip().rstrip('/')
    u = urlsplit(value)
    require(u.scheme in ('http', 'https') and u.hostname and not u.username and not u.password
            and not u.query and not u.fragment and re.fullmatch(r'[\w./:-]*', u.path)
            and '..' not in u.path and not re.search(r'[\s\\@]', value))
    return value


def integration(config):
    url = os.getenv('JACKETT_URL') or config.get('url', '')
    deployment_key = secret('JACKETT_API_KEY')
    key = deployment_key or (config.get('apiKey', '') if url.rstrip('/') == config.get('url') else '')
    # A deployment secret must never be sent to a client-supplied destination.
    require(not deployment_key or os.getenv('JACKETT_URL'), 'configuration')
    return dict(url=address(url) if url else '', apiKey=key, managed=bool(deployment_key),
                tmdb=secret('TMDB_TOKEN') or config.get('tmdb', ''),
                proxy=os.getenv('JACKETT_PROXY', ''))


SITE_TYPES = ('private', 'semi-private', 'public')
MAX_SITES = 200


def site_view(site):
    return {
        **site,
        'type': site.get('type') or 'private',
        'missingInJackett': bool(site.get('missingInJackett', False)),
    }


def site_config(body, sites, key):
    index = body['indexer'].strip()
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}', index)
            and '..' not in index and index.lower() != 'all')
    require(not any(s['indexer'].lower() == index.lower() and k != key for k, s in sites.items()), 'exists')
    name = body['name'].strip()
    require(0 < len(name) <= 80 and type(body['enabled']) is bool)
    timeout, interval = int(body['timeout']), int(body['interval'])
    require(2 <= timeout <= 120 and 1 <= interval <= 300)
    site_type = (body.get('type') or 'private').strip().lower()
    require(site_type in SITE_TYPES)
    missing = bool(body.get('missingInJackett', False))
    categories = body.get('categories', {})
    require(isinstance(categories, dict) and all(re.fullmatch(r'\d+', k) and
            isinstance(v, str) and 0 < len(v.strip()) <= 128 for k, v in categories.items()))
    return dict(id=key, indexer=index, provider='jackett', name=name, enabled=body['enabled'],
                timeout=timeout, interval=interval, categories=categories, type=site_type,
                missingInJackett=missing,
                address=address(body['address']) if body.get('address') else '')


# Striped locks bound the number of worker resources even after indexer deletion.
slots = threading.BoundedSemaphore(4)
lanes = [(threading.Lock(), [0.0]) for _ in range(257)]
cancelled = Cache(1024)


class Context:
    def __init__(self, site, session, search_id=''):
        self.site = site
        self.cancel_key = (session, search_id)
        self.end = time.monotonic() + site['timeout']

    def remaining(self):
        require(not cancelled.get(self.cancel_key), 'cancelled')
        left = self.end - time.monotonic()
        require(left > 0, 'timeout')
        return left

    def run(self, action):
        lock, last = lanes[hash(self.site['indexer']) % len(lanes)]
        require(lock.acquire(timeout=self.remaining()), 'timeout')
        try:
            delay = last[0] - time.monotonic()
            if delay > 0:
                time.sleep(min(self.remaining(), delay))
            require(slots.acquire(timeout=self.remaining()), 'timeout')
            try:
                self.remaining()
                last[0] = time.monotonic() + self.site['interval']
                return action()
            finally:
                slots.release()
        finally:
            lock.release()
