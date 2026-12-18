import re
import threading
import time
from collections import deque

_log_lock = threading.Lock()
EVENTS = deque(maxlen=300)   # recent notable events, shown on /status


def log(*a):
    with _log_lock:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def event(kind, **data):
    data.update(kind=kind, ts=time.time())
    EVENTS.appendleft(data)


class TTLCache:
    """Small thread-safe cache: get_or_set(key, fn, ttl_fn) caches fn()'s value (exceptions are not cached)."""

    def __init__(self, max_items=3000):
        self._d, self._lock, self._max = {}, threading.Lock(), max_items

    def get(self, key):
        with self._lock:
            v = self._d.get(key)
            return v[1] if v and v[0] > time.time() else None

    def put(self, key, val, ttl):
        now = time.time()
        with self._lock:
            self._d[key] = (now + ttl, val)
            if len(self._d) > self._max:
                for k in [k for k, (exp, _) in self._d.items() if exp < now]:
                    self._d.pop(k, None)

    def get_or_set(self, key, fn, ttl_fn):
        with self._lock:
            v = self._d.get(key)
            if v and v[0] > time.time():
                return v[1], True
        val = fn()
        self.put(key, val, ttl_fn(val))
        return val, False


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def norm_imdb(v):
    v = (v or "").strip()
    if not v:
        return None
    return v if v.startswith("tt") else "tt" + v


def to_int(v):
    v = (v or "").strip()
    return int(v) if v.isdigit() else None


def human_size(text):
    m = re.search(r"([\d.,]+)\s*(TB|GB|MB)", text or "")
    if not m:
        return 0
    n = float(m.group(1).replace(",", "."))
    return int(n * {"MB": 1 << 20, "GB": 1 << 30, "TB": 1 << 40}[m.group(2)])


def basename(path):
    return (path or "").replace("\\", "/").rstrip("/").split("/")[-1]


def ep_key(season, ep):
    return "S%02dE%02d" % (season, ep)
