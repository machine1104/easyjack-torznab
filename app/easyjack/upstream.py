"""Easy Streams (Stremio addon protocol) and Cinemeta (titles, years, episode counts)."""
import json
import re
import threading
import time
import urllib.parse
import urllib.request

from . import __version__, config
from .util import TTLCache

UA = "Mozilla/5.0 (compatible; easyjack/%s)" % __version__
_spacing = threading.Lock()
_last = [0.0]
streams_cache = TTLCache()
meta_cache = TTLCache()


def http_json(url):
    with _spacing:  # be polite with the remote servers
        wait = config.MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=config.UPSTREAM_TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def streams(path):
    """Streams for 'series/tt123:1:2' or 'movie/tt123' -> (list, cache_hit)."""
    prefix = (config.ES_CONFIG + "/") if config.ES_CONFIG else ""
    url = "%s/%sstream/%s.json" % (config.ES_BASE, prefix, path)
    return streams_cache.get_or_set(path, lambda: http_json(url).get("streams") or [],
                                    lambda v: config.CACHE_TTL if v else config.EMPTY_TTL)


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
