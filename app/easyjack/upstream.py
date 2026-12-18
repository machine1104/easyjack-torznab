"""Easy Streams (Stremio addon protocol) and Cinemeta (titles, years, episode counts)."""
import collections
import json
import re
import urllib.error
from concurrent.futures import ThreadPoolExecutor
import threading
import time
import urllib.parse
import urllib.request

from . import __version__, config
from .util import TTLCache, log

UA = "Mozilla/5.0 (compatible; easyjack/%s)" % __version__
_spacing = {}       # host -> lock: polite spacing per remote server
_last = {}
streams_cache = TTLCache()
meta_cache = TTLCache()


def http_json(url):
    host = urllib.parse.urlparse(url).netloc
    lock = _spacing.setdefault(host, threading.Lock())
    with lock:  # be polite with the remote servers
        wait = config.MIN_INTERVAL - (time.time() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _last[host] = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=config.UPSTREAM_TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


class Skipped(Exception):
    """Source not asked (request budget used up or cooling down after a 429)."""


_budget_lock = threading.Lock()
_hits = collections.defaultdict(collections.deque)   # source -> timestamps of recent requests
_cooldown = {}                                       # source -> epoch until which it is not asked


def _take_budget(name, per_min):
    now = time.time()
    with _budget_lock:
        if _cooldown.get(name, 0) > now:
            return False
        if per_min:
            q = _hits[name]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= per_min:
                return False
            q.append(now)
        return True


def budget_left(name):
    """Requests still allowed to this source in the current minute (None = unlimited)."""
    for n, _, per_min in config.SOURCES:
        if n == name:
            if _cooldown.get(n, 0) > time.time():
                return 0
            if not per_min:
                return None
            with _budget_lock:
                return max(0, per_min - sum(1 for t in _hits[n] if time.time() - t <= 60))
    return 0


def _source_streams(name, base, path, per_min=0):
    if not _take_budget(name, per_min):
        raise Skipped(name)
    try:
        out = http_json("%s/stream/%s.json" % (base, path)).get("streams") or []
    except urllib.error.HTTPError as e:
        if e.code == 429:
            wait = int(e.headers.get("Retry-After") or 120)
            _cooldown[name] = time.time() + wait + 5
            log("fonte %s: troppe richieste (429), in pausa per %d s" % (name, wait))
        else:
            log("fonte %s fallita per %s: %r" % (name, path, e))
        raise
    except Exception as e:
        log("fonte %s fallita per %s: %r" % (name, path, e))
        raise
    for s in out:
        s["_source"] = name
    return out


def streams(path, skip=()):
    """Streams for 'series/tt123:1:2' or 'movie/tt123' from every source (except those in skip), merged
    by info hash (a torrent found by more sources keeps the first answer and lists all of them)
    -> (list, cache_hit). An answer missing a source is cached only briefly."""
    hit = streams_cache.get(path)
    if hit is not None:
        return hit, True
    sources = [s for s in config.SOURCES if s[0] not in skip]
    with ThreadPoolExecutor(max_workers=max(1, len(sources))) as pool:
        jobs = [pool.submit(_source_streams, n, b, path, pm) for n, b, pm in sources]
    merged, by_hash, ok, partial = [], {}, 0, len(sources) < len(config.SOURCES)
    for j in jobs:
        try:
            res = j.result()
            ok += 1
        except Exception:
            partial = True
            continue
        for s in res:
            h = (s.get("infoHash") or "").lower()
            if h and h in by_hash:
                prev = by_hash[h]
                prev["_sources"] = prev.get("_sources", [prev["_source"]]) + [s["_source"]]
                if not (prev.get("_meta") or {}).get("seeders") and (s.get("_meta") or {}).get("seeders"):
                    prev["_meta"] = s["_meta"]
                continue
            if h:
                by_hash[h] = s
            merged.append(s)
    if not ok:
        raise RuntimeError("nessuna fonte ha risposto")
    streams_cache.put(path, merged, config.EMPTY_TTL if (partial or not merged) else config.CACHE_TTL)
    return merged, False


def search_title(kind, q):
    url = "%s/catalog/%s/top/search=%s.json" % (config.CINEMETA, kind, urllib.parse.quote(q))
    return meta_cache.get_or_set("cm:%s:%s" % (kind, q.lower()), lambda: http_json(url).get("metas") or [],
                                 lambda v: config.META_TTL if v else config.EMPTY_TTL)[0]


def meta(kind, imdb):
    """{"name", "year", "eps": {season: episode_count}}"""
    def fetch():
        m = http_json("%s/meta/%s/%s.json" % (config.CINEMETA, kind, imdb)).get("meta") or {}
        y = re.search(r"(?:19|20)\d{2}", str(m.get("year") or m.get("releaseInfo") or ""))
        eps = {}
        for v in m.get("videos") or []:
            try:
                s_, e_ = int(v.get("season")), int(v.get("episode") or v.get("number"))
            except (TypeError, ValueError):
                continue
            if s_ > 0 and e_ > 0:
                eps[s_] = max(eps.get(s_, 0), e_)
        return {"name": m.get("name"), "year": y.group(0) if y else None, "eps": eps}
    return meta_cache.get_or_set("meta:%s:%s" % (kind, imdb), fetch, lambda v: config.META_TTL)[0]
