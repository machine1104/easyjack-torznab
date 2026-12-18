#!/usr/bin/env python3
"""EasyJack -> Torznab bridge (prototype).

Translates Torznab searches (Prowlarr/Sonarr/Radarr) into Stremio addon
"stream" requests against Easy Streams and returns the torrent streams
(infoHash + trackers) as Torznab items with magnet links.
Only the Python standard library is used.
"""
import json
import os
import random
import re
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape, quoteattr

ES_BASE = os.environ.get("ES_BASE", "https://easystreams.realbestia.com").rstrip("/")
ES_CONFIG = os.environ.get("ES_CONFIG", "").strip("/")
API_KEY = os.environ.get("API_KEY", "")
CACHE_TTL = int(os.environ.get("CACHE_TTL", "1800"))
EMPTY_TTL = int(os.environ.get("EMPTY_TTL", "300"))
MIN_INTERVAL = float(os.environ.get("MIN_INTERVAL", "0.7"))
ALLOW_PACKS = os.environ.get("ALLOW_PACKS", "0") == "1"
FAKE_SEEDERS = int(os.environ.get("FAKE_SEEDERS", "5"))   # used when no tracker answers the scrape
# Real seeders/peers: ask public UDP trackers (BEP 15 scrape); the best answer per torrent is used.
SCRAPE = os.environ.get("SCRAPE", "1") == "1"
SCRAPE_TRACKERS = [t.strip() for t in os.environ.get("SCRAPE_TRACKERS", ",".join([
    "udp://tracker.opentrackr.org:1337/announce", "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce", "udp://open.demonii.com:1337/announce",
    "udp://exodus.desync.com:6969/announce", "udp://tracker.qu.ax:6969/announce"])).split(",") if t.strip()]
SCRAPE_TIMEOUT = float(os.environ.get("SCRAPE_TIMEOUT", "3"))
SCRAPE_TTL = int(os.environ.get("SCRAPE_TTL", "1800"))
SAMPLE_ID = os.environ.get("SAMPLE_ID", "tt0133093")
SAMPLE_SERIES_ID = os.environ.get("SAMPLE_SERIES_ID", "tt0944947")
EMPTY_SAMPLE = os.environ.get("EMPTY_SAMPLE", "1") == "1"  # 0 = empty queries (RSS) return nothing
# Simulated RSS: build the "latest releases" feed from what Sonarr/Radarr are still missing.
RSS_SIMULATE = os.environ.get("RSS_SIMULATE", "1") == "1"
SONARR_URL = os.environ.get("SONARR_URL", "").rstrip("/")
SONARR_KEY = os.environ.get("SONARR_KEY", "")
RADARR_URL = os.environ.get("RADARR_URL", "").rstrip("/")
RADARR_KEY = os.environ.get("RADARR_KEY", "")
RSS_MAX_FETCH = int(os.environ.get("RSS_MAX_FETCH", "6"))        # upstream queries per RSS call
RSS_RECENT_TTL = int(os.environ.get("RSS_RECENT_TTL", "1800"))   # recheck of items aired < 7 days ago
RSS_OLD_TTL = int(os.environ.get("RSS_OLD_TTL", "21600"))        # recheck of older items
RSS_UPGRADES = os.environ.get("RSS_UPGRADES", "1") == "1"        # also offer releases for items we already have
RSS_UPGRADE_RECENT_TTL = int(os.environ.get("RSS_UPGRADE_RECENT_TTL", "3600"))
RSS_UPGRADE_OLD_TTL = int(os.environ.get("RSS_UPGRADE_OLD_TTL", "86400"))
SEASON_SEARCH = os.environ.get("SEASON_SEARCH", "1") == "1"       # whole-season searches query every episode
SEASON_WORKERS = int(os.environ.get("SEASON_WORKERS", "4"))       # parallel upstream requests per season search
SEASON_MAX_EPS = int(os.environ.get("SEASON_MAX_EPS", "40"))      # episodes queried at most per season
STATE_FILE = os.environ.get("STATE_FILE", "/data/state.json")
PORT = int(os.environ.get("PORT", "8001"))
UA = "Mozilla/5.0 (compatible; easyjack-torznab/0.1)"
CINEMETA = "https://v3-cinemeta.strem.io"

_cache = {}
_cache_lock = threading.Lock()
_up_lock = threading.Lock()
_last_call = [0.0]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def http_json(url, timeout=40):
    with _up_lock:  # spacing between upstream calls, be polite with the remote server
        wait = MIN_INTERVAL - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def cached(key, fn):
    now = time.time()
    with _cache_lock:
        v = _cache.get(key)
        if v and v[0] > now:
            return v[1], True
    val = fn()  # exceptions are not cached
    ttl = CACHE_TTL if val else EMPTY_TTL
    with _cache_lock:
        _cache[key] = (now + ttl, val)
        if len(_cache) > 2000:
            for k in [k for k, (exp, _) in _cache.items() if exp < now]:
                _cache.pop(k, None)
    return val, False


def es_streams(path):
    prefix = (ES_CONFIG + "/") if ES_CONFIG else ""
    url = "%s/%sstream/%s.json" % (ES_BASE, prefix, path)
    return http_json(url).get("streams") or []


def cinemeta_search(kind, q):
    url = "%s/catalog/%s/top/search=%s.json" % (CINEMETA, kind, urllib.parse.quote(q))
    return http_json(url).get("metas") or []


def cinemeta_meta(kind, imdb):
    url = "%s/meta/%s/%s.json" % (CINEMETA, kind, imdb)
    m = http_json(url).get("meta") or {}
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


def pack_title(title, last, first=1):
    """One torrent holds several episodes: present it as a multi-episode release S01E<first>-E<last>
    (the whole season when first=1 and last=number of episodes)."""
    # (?<![A-Za-z0-9]) instead of \b so that "Name_S02E01_Title" is matched too
    t = re.sub(r"(?<![A-Za-z0-9])S(\d{1,2})E\d{1,3}(?:-?E\d{1,3})?(?![0-9])",
               lambda m: "S%sE%02d-E%02d" % (m.group(1), first, last), title, count=1, flags=re.I)
    if t == title:  # "2x01" style
        t = re.sub(r"(?<![A-Za-z0-9])(\d{1,2})x\d{2,3}(?![0-9])",
                   lambda m: "S%02dE%02d-E%02d" % (int(m.group(1)), first, last), title, count=1)
    return re.sub(r"(S\d{1,2}E\d{2}-E\d{2})\s*-\s*[^\[\]]+?(?=\s*\[)", r"\1", t)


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


def human_size(desc):
    m = re.search(r"💾\s*([\d.,]+)\s*(TB|GB|MB)", desc or "")
    if not m:
        return 0
    n = float(m.group(1).replace(",", "."))
    return int(n * {"MB": 1 << 20, "GB": 1 << 30, "TB": 1 << 40}[m.group(2)])


def category_ids(kind, title):
    t = title.lower()
    if re.search(r"2160|\b4k\b|uhd", t):
        q = "UHD"
    elif re.search(r"1080|720|\bhd\b", t):
        q = "HD"
    else:
        q = "SD"
    if kind == "movie":
        return [2000, {"UHD": 2045, "HD": 2040, "SD": 2030}[q]]
    cats = [5000, {"UHD": 5045, "HD": 5040, "SD": 5030}[q]]
    if re.search(r"\b(jap|jpn|anime)\b", t):
        cats.append(5070)
    return cats


def build_items(streams, kind, name, season, ep, stats, imdb=None, tmdb=None, year=None,
                pack_hashes=(), n_eps=None, pack_ranges=None):
    """pack_ranges: {hash: (first_ep, last_ep)} when the episodes a pack holds are known (season search)."""
    items, seen = [], set()
    pack_ranges = pack_ranges or {}
    for s in streams:
        h = (s.get("infoHash") or "").lower()
        if not h:
            stats["no_hash"] += 1
            continue
        if h in seen:
            stats["dupes"] += 1
            continue
        idx = s.get("fileIdx")
        is_pack = kind == "series" and (idx not in (None, 0) or h in pack_hashes)
        if is_pack and not ALLOW_PACKS:
            stats["packs"] += 1
            continue
        bh = s.get("behaviorHints") or {}
        desc = s.get("description") or ""
        fn = bh.get("filename") or ""
        if not fn:
            m = re.search(r"📁\s*(.+?)\s+(?:🎥|📺|🎞|🎧|🔊|🗣|💾|🔍)", desc)
            fn = m.group(1) if m else ""
        if not fn:
            stats["no_name"] += 1
            continue
        seen.add(h)
        title = re.sub(r"\.(mkv|mp4|avi|m4v|ts|wmv)$", "", fn.split("/")[-1], flags=re.I)
        if kind == "series" and name and season is not None and ep is not None \
                and not re.search(r"S\d{1,2}E\d{1,3}|\b\d{1,2}x\d{2}\b", title, re.I):
            title = "%s S%02dE%02d %s" % (name, season, ep, title)
        size_mult = 1
        if is_pack and h in pack_ranges:
            first, last = pack_ranges[h]
            title = pack_title(title, last, first)
            size_mult = last - first + 1
            stats["pack_items"] = stats.get("pack_items", 0) + 1
        elif is_pack and n_eps and n_eps > 1:
            title = pack_title(title, n_eps)
            size_mult = n_eps
            stats["pack_items"] = stats.get("pack_items", 0) + 1
        if name and norm(name) not in norm(title):  # help Sonarr/Radarr match the official title
            clean = name.replace(":", " ")
            if kind == "movie":
                title = "%s%s %s" % (clean, (" (%s)" % year) if year else "", title)
            else:
                title = "%s %s" % (clean, title)
            stats["name_prefixed"] = stats.get("name_prefixed", 0) + 1
        if "\U0001F1EE\U0001F1F9" in desc and not re.search(r"\bITA(LIAN[OA]?)?\b|\bMULTI\b", title, re.I):
            title += " ITA"
            stats["ita_tagged"] += 1
        size = (int(bh.get("videoSize") or 0) or human_size(desc)) * size_mult
        trackers = []
        for x in s.get("sources") or []:
            if isinstance(x, str) and x.startswith("tracker:"):
                trackers.append(x[8:])
        magnet = "magnet:?xt=urn:btih:%s&dn=%s%s" % (
            h, urllib.parse.quote(title),
            "".join("&tr=" + urllib.parse.quote(t, safe="") for t in trackers[:20]))
        items.append({"title": title, "hash": h, "size": size, "magnet": magnet,
                      "cats": category_ids(kind, title), "imdb": imdb, "tmdb": tmdb})
    return items


def render_caps():
    return ('<?xml version="1.0" encoding="UTF-8"?><caps>'
            '<server version="1.0" title="EasyJack bridge"/>'
            '<limits max="100" default="50"/>'
            '<searching>'
            '<search available="yes" supportedParams="q"/>'
            '<tv-search available="yes" supportedParams="q,season,ep,imdbid,tmdbid"/>'
            '<movie-search available="yes" supportedParams="q,imdbid,tmdbid"/>'
            '</searching><categories>'
            '<category id="2000" name="Movies"/><category id="2030" name="Movies/SD"/>'
            '<category id="2040" name="Movies/HD"/><category id="2045" name="Movies/UHD"/>'
            '<category id="5000" name="TV"/><category id="5030" name="TV/SD"/>'
            '<category id="5040" name="TV/HD"/><category id="5045" name="TV/UHD"/>'
            '<category id="5070" name="TV/Anime"/>'
            '</categories></caps>')


_scrape_cache = {}   # infohash -> (expires, seeders, leechers)
_scrape_lock = threading.Lock()


def _udp_scrape(tracker, hashes):
    """BEP 15 scrape of up to 74 hashes on one UDP tracker -> {hash: (seeders, leechers)}."""
    m = re.match(r"udp://([^:/]+):(\d+)", tracker)
    if not m:
        return {}
    addr, out = (m.group(1), int(m.group(2))), {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
        sk.settimeout(SCRAPE_TIMEOUT)
        tid = random.getrandbits(32)
        sk.sendto(struct.pack(">QII", 0x41727101980, 0, tid), addr)
        r = sk.recv(2048)
        if len(r) < 16 or struct.unpack(">II", r[:8]) != (0, tid):
            return {}
        conn = r[8:16]
        for i in range(0, len(hashes), 74):
            chunk = hashes[i:i + 74]
            tid = random.getrandbits(32)
            sk.sendto(conn + struct.pack(">II", 2, tid) + b"".join(bytes.fromhex(h) for h in chunk), addr)
            r = sk.recv(8 + 12 * len(chunk) + 64)
            if len(r) < 8 or struct.unpack(">II", r[:8]) != (2, tid):
                continue
            for j, h in enumerate(chunk):
                if len(r) >= 8 + 12 * (j + 1):
                    se, _, le = struct.unpack(">III", r[8 + 12 * j:20 + 12 * j])
                    out[h] = (se, le)
    return out


def scrape_counts(hashes):
    """{hash: (seeders, leechers)} from the public trackers (max over trackers, cached).
    Hashes no tracker answered for are left out (the caller falls back to FAKE_SEEDERS)."""
    if not SCRAPE or not hashes:
        return {}
    now, res, todo = time.time(), {}, []
    with _scrape_lock:
        for h in hashes:
            c = _scrape_cache.get(h)
            if c and c[0] > now:
                if c[1] is not None:
                    res[h] = (c[1], c[2])
            else:
                todo.append(h)
    if todo:
        best = {}

        def one(tr):
            try:
                return _udp_scrape(tr, todo)
            except Exception:
                return {}
        with ThreadPoolExecutor(max_workers=max(1, len(SCRAPE_TRACKERS))) as pool:
            for got in pool.map(one, SCRAPE_TRACKERS):
                for h, (se, le) in got.items():
                    ps, pl = best.get(h, (0, 0))
                    best[h] = (max(ps, se), max(pl, le))
        with _scrape_lock:
            for h in todo:
                v = best.get(h)
                _scrape_cache[h] = (now + (SCRAPE_TTL if v else 300), v[0] if v else None, v[1] if v else None)
        res.update(best)
        log("scrape: %d torrent, %d con risposta dai tracker" % (len(todo), len(best)))
    return res


def render_feed(items):
    now = formatdate(usegmt=True)
    counts = scrape_counts([it["hash"] for it in items])
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" '
           'xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>',
           '<title>EasyJack (bridge)</title><description>EasyJack via EasyStreams</description>'
           '<link>http://localhost/</link>']
    for it in items:
        a = lambda n, v: '<torznab:attr name="%s" value=%s/>' % (n, quoteattr(str(v)))
        out.append("<item>")
        out.append("<title>%s</title>" % escape(it["title"]))
        out.append("<guid>%s</guid>" % it["hash"])
        out.append("<link>%s</link>" % escape(it["magnet"]))
        out.append("<pubDate>%s</pubDate>" % (formatdate(it["ts"], usegmt=True) if it.get("ts") else now))
        out.append("<size>%d</size>" % it["size"])
        out.append('<enclosure url=%s length="%d" type="application/x-bittorrent"/>'
                   % (quoteattr(it["magnet"]), it["size"]))
        for c in it["cats"]:
            out.append("<category>%d</category>" % c)
            out.append(a("category", c))
        se, le = counts.get(it["hash"], (FAKE_SEEDERS, 0))
        out += [a("size", it["size"]), a("seeders", se), a("peers", se + le),
                a("infohash", it["hash"]), a("magneturl", it["magnet"]),
                a("downloadvolumefactor", 1), a("uploadvolumefactor", 1)]
        if it.get("imdb") and str(it["imdb"]).startswith("tt"):
            out += [a("imdb", str(it["imdb"])[2:]), a("imdbid", it["imdb"])]
        if it.get("tmdb"):
            out.append(a("tmdbid", it["tmdb"]))
        out.append("</item>")
    out.append("</channel></rss>")
    return "".join(out)


def render_error(code, desc):
    return '<?xml version="1.0" encoding="UTF-8"?><error code="%d" description=%s/>' % (code, quoteattr(desc))


_rss_lock = threading.Lock()
_rss_checked = {}   # path -> (checked_at, streams)  (memory only)
_first_seen = {}    # infohash -> epoch of first time we returned it (persisted)
_state_loaded = [False]


def _load_state():
    if _state_loaded[0]:
        return
    _state_loaded[0] = True
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            _first_seen.update(json.load(f).get("first_seen", {}))
    except Exception:
        pass


def _save_state():
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"first_seen": _first_seen}, f)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log("stato non salvato:", e)


def arr_get(base, key, path):
    req = urllib.request.Request(base + path, headers={"X-Api-Key": key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _iso_epoch(s):
    try:
        import calendar
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return None


_cand_cache = {}


def rss_candidates(kind):
    """Missing items first, then upgrade candidates; cached for 10 minutes."""
    c = _cand_cache.get(kind)
    if c and c[0] > time.time():
        return c[1]
    out = _missing_candidates(kind)
    if RSS_UPGRADES:
        have = {x["path"] for x in out}
        try:
            out += [x for x in _upgrade_candidates(kind) if x["path"] not in have]
        except Exception as e:
            log("rss: candidati upgrade falliti", repr(e))
    _cand_cache[kind] = (time.time() + 600, out)
    return out


def _upgrade_candidates(kind):
    """Monitored items that already have a file but whose custom-format score is below the profile cutoff.
    (Sonarr/Radarr 'cutoff unmet' only looks at quality, which is useless with a single quality group.)"""
    out, now = [], time.time()
    if kind == "series":
        profs = {p["id"]: p for p in arr_get(SONARR_URL, SONARR_KEY, "/api/v3/qualityprofile")}
        for s in arr_get(SONARR_URL, SONARR_KEY, "/api/v3/series"):
            pr = profs.get(s.get("qualityProfileId")) or {}
            cutoff = pr.get("cutoffFormatScore") or 0
            if not (s.get("monitored") and s.get("imdbId") and pr.get("upgradeAllowed") and cutoff > 0):
                continue
            for e in arr_get(SONARR_URL, SONARR_KEY, "/api/v3/episode?seriesId=%d&includeEpisodeFile=true" % s["id"]):
                if not (e.get("monitored") and e.get("hasFile")):
                    continue
                have = (e.get("episodeFile") or {}).get("customFormatScore") or 0
                if have >= cutoff:
                    continue
                aired = _iso_epoch(e.get("airDateUtc") or "") or 0
                out.append({"path": "series/%s:%d:%d" % (s["imdbId"], e["seasonNumber"], e["episodeNumber"]),
                            "kind": "series", "name": s.get("title"), "season": e["seasonNumber"],
                            "ep": e["episodeNumber"], "imdb": s["imdbId"], "year": None, "upgrade": True,
                            "age_days": (now - aired) / 86400.0 if aired else 999})
    else:
        profs = {p["id"]: p for p in arr_get(RADARR_URL, RADARR_KEY, "/api/v3/qualityprofile")}
        for m in arr_get(RADARR_URL, RADARR_KEY, "/api/v3/movie"):
            pr = profs.get(m.get("qualityProfileId")) or {}
            cutoff = pr.get("cutoffFormatScore") or 0
            if not (m.get("monitored") and m.get("hasFile") and m.get("imdbId") and pr.get("upgradeAllowed") and cutoff > 0):
                continue
            files = arr_get(RADARR_URL, RADARR_KEY, "/api/v3/moviefile?movieId=%d" % m["id"])
            have = (files[0].get("customFormatScore") if files else None) or 0
            if have >= cutoff:
                continue
            rel = _iso_epoch(m.get("digitalRelease") or m.get("physicalRelease") or m.get("inCinemas") or "") or 0
            out.append({"path": "movie/%s" % m["imdbId"], "kind": "movie", "name": m.get("title"),
                        "season": None, "ep": None, "imdb": m["imdbId"], "upgrade": True,
                        "year": str(m.get("year")) if m.get("year") else None,
                        "age_days": (now - rel) / 86400.0 if rel else 999})
    return out


def _missing_candidates(kind):
    """Items Sonarr/Radarr are still missing (monitored and already released/aired)."""
    out, now = [], time.time()
    if kind == "series":
        d = arr_get(SONARR_URL, SONARR_KEY, "/api/v3/wanted/missing?page=1&pageSize=100&sortKey=airDateUtc"
                    "&sortDirection=descending&includeSeries=true&monitored=true")
        for r in d.get("records", []):
            s = r.get("series") or {}
            imdb = s.get("imdbId")
            if not imdb or r.get("seasonNumber") is None or r.get("episodeNumber") is None:
                continue
            aired = _iso_epoch(r.get("airDateUtc") or "") or 0
            out.append({"path": "series/%s:%d:%d" % (imdb, r["seasonNumber"], r["episodeNumber"]),
                        "kind": "series", "name": s.get("title"), "season": r["seasonNumber"],
                        "ep": r["episodeNumber"], "imdb": imdb, "year": None,
                        "age_days": (now - aired) / 86400.0 if aired else 999})
    else:
        for m in arr_get(RADARR_URL, RADARR_KEY, "/api/v3/movie"):
            if not (m.get("monitored") and not m.get("hasFile") and m.get("isAvailable") and m.get("imdbId")):
                continue
            rel = _iso_epoch(m.get("digitalRelease") or m.get("physicalRelease") or m.get("inCinemas") or "") or 0
            out.append({"path": "movie/%s" % m["imdbId"], "kind": "movie", "name": m.get("title"),
                        "season": None, "ep": None, "imdb": m["imdbId"],
                        "year": str(m.get("year")) if m.get("year") else None,
                        "age_days": (now - rel) / 86400.0 if rel else 999})
    return out


def rss_feed(kind):
    """Simulated RSS: latest releases for what is still missing, polite towards the upstream server."""
    with _rss_lock:
        _load_state()
        t0 = time.time()
        cands = rss_candidates(kind)
        now = time.time()

        def ttl(c):
            young = c["age_days"] < 7
            if c.get("upgrade"):
                return RSS_UPGRADE_RECENT_TTL if young else RSS_UPGRADE_OLD_TTL
            return RSS_RECENT_TTL if young else RSS_OLD_TTL
        due = [c for c in cands if now - _rss_checked.get(c["path"], (0, None))[0] > ttl(c)]
        # missing items before upgrades, then the least recently checked first
        due.sort(key=lambda c: (1 if c.get("upgrade") else 0, _rss_checked.get(c["path"], (0, None))[0]))
        fetched = 0
        for c in due[:RSS_MAX_FETCH]:
            try:
                _rss_checked[c["path"]] = (time.time(), es_streams(c["path"]))
                fetched += 1
            except Exception as e:
                log("rss: upstream fallito per", c["path"], repr(e))
        items, seen = [], set()
        stats = {"no_hash": 0, "dupes": 0, "packs": 0, "no_name": 0, "ita_tagged": 0}
        for c in cands:
            st = _rss_checked.get(c["path"])
            if not st:
                continue
            n_eps = None
            if c["kind"] == "series" and c.get("imdb"):
                try:
                    mt, _ = cached("meta:series:%s" % c["imdb"], lambda: cinemeta_meta("series", c["imdb"]))
                    n_eps = (mt.get("eps") or {}).get(c["season"])
                except Exception:
                    pass
            for it in build_items(st[1], c["kind"], c["name"], c["season"], c["ep"], stats, c["imdb"], None, c["year"],
                                  n_eps=n_eps):
                if it["hash"] in seen:
                    continue
                seen.add(it["hash"])
                it["ts"] = _first_seen.setdefault(it["hash"], time.time())
                items.append(it)
        items.sort(key=lambda i: i["ts"], reverse=True)
        _save_state()
        nup = sum(1 for c in cands if c.get("upgrade"))
        log("rss", kind, "| mancanti=%d upgrade=%d dovuti=%d interrogati=%d | items=%d | %d ms"
            % (len(cands) - nup, nup, len(due), fetched, len(items), (time.time() - t0) * 1000))
        return items


def season_search(ident, name, season, n_eps, imdb=None, tmdb=None):
    """Whole-season search (Sonarr season/interactive search): Easy Streams only answers per episode,
    so every episode of the season is queried (in parallel, cached) and the results are merged.
    A torrent returned for two or more episodes is a pack and is listed once as S01E<first>-E<last>,
    with the range of episodes it was actually returned for (a 2-episode torrent is not a whole season)."""
    if not SEASON_SEARCH:
        log("search stagione %s:%d disattivata (SEASON_SEARCH=0)" % (ident, season))
        return []
    if not n_eps:
        log("search stagione %s:%d: numero di episodi sconosciuto, ignorata" % (ident, season))
        return []
    eps = list(range(1, min(n_eps, SEASON_MAX_EPS) + 1))

    def fetch(e):
        path = "series/%s:%d:%d" % (ident, season, e)
        try:
            return e, cached("st:" + path, lambda: es_streams(path))[0]
        except Exception as ex:
            log("search stagione: upstream fallito per", path, repr(ex))
            return e, []

    with ThreadPoolExecutor(max_workers=max(1, SEASON_WORKERS)) as pool:
        per_ep = dict(pool.map(fetch, eps))
    seen_in = {}
    for e in eps:
        for h in {(x.get("infoHash") or "").lower() for x in per_ep.get(e) or []} - {""}:
            seen_in.setdefault(h, []).append(e)
    ranges = {h: (min(es), max(es)) for h, es in seen_in.items() if len(es) > 1}
    packs = set(ranges)
    stats = {"no_hash": 0, "dupes": 0, "packs": 0, "no_name": 0, "ita_tagged": 0}
    imdb_tt = imdb if (imdb and str(imdb).startswith("tt")) else None
    pack_items, ep_items, seen = [], [], set()
    for e in eps:
        for it in build_items(per_ep.get(e) or [], "series", name, season, e, stats, imdb_tt, tmdb or None,
                              pack_hashes=packs, n_eps=n_eps, pack_ranges=ranges):
            if it["hash"] in seen:
                continue
            seen.add(it["hash"])
            (pack_items if it["hash"] in packs else ep_items).append(it)
    return pack_items + ep_items


def do_search(t, p):
    t0 = time.time()
    q = (p.get("q") or "").strip()
    season, ep = to_int(p.get("season")), to_int(p.get("ep"))
    if t == "movie":
        kind = "movie"
    elif t == "tvsearch":
        kind = "series"
    else:
        m = re.search(r"^(.+?)\s+S(\d{1,2})E(\d{1,3})\b", q, re.I)
        ms = re.search(r"^(.+?)\s+S(\d{1,2})$", q, re.I)
        if m:
            kind, q, season, ep = "series", m.group(1).strip(), int(m.group(2)), int(m.group(3))
        elif ms:  # "Name S02" = whole season
            kind, q, season, ep = "series", ms.group(1).strip(), int(ms.group(2)), None
        else:
            kind = "movie"
    imdb, tmdb = norm_imdb(p.get("imdbid")), (p.get("tmdbid") or "").strip()
    name, sample, n_eps = None, False, None

    if not imdb and not tmdb and not q:  # empty query = RSS / connectivity test
        cats = [int(c) for c in re.findall(r"\d+", p.get("cat") or "")]
        want_tv = t == "tvsearch" or (any(5000 <= c < 6000 for c in cats) and not any(2000 <= c < 3000 for c in cats))
        if RSS_SIMULATE and ((want_tv and SONARR_URL and SONARR_KEY) or (not want_tv and RADARR_URL and RADARR_KEY)):
            try:
                return rss_feed("series" if want_tv else "movie")[:min(to_int(p.get("limit")) or 100, 100)]
            except Exception as e:
                log("rss: errore", repr(e))
                return []
        if not EMPTY_SAMPLE:
            log("search", t, "vuota (RSS/test): nessun risultato, EMPTY_SAMPLE=0")
            return []
        sample = True
        if want_tv:
            kind, imdb, season, ep, name = "series", SAMPLE_SERIES_ID, 1, 1, "Game of Thrones"
        else:
            kind, imdb = "movie", SAMPLE_ID
    if not imdb and not tmdb:  # text query -> IMDb id through Cinemeta (the year, if given, picks the match)
        ym = re.search(r"\s+((?:19|20)\d{2})$", q)
        year = ym.group(1) if ym else None
        qc = q[:ym.start()] if ym else q
        metas, _ = cached("cm:%s:%s" % (kind, qc.lower()), lambda: cinemeta_search(kind, qc))
        if not metas:
            log("search", t, "q=%r -> nessun titolo trovato su Cinemeta" % q)
            return []
        pick = metas[0]
        if year:
            for mm in metas:
                if str(mm.get("year") or mm.get("releaseInfo") or "").startswith(year):
                    pick = mm
                    break
        imdb, name = pick.get("imdb_id") or pick.get("id"), pick.get("name")
    if kind == "series":
        if season is None:
            log("search", t, "serie senza stagione: ignorata")
            return []
        if imdb:
            try:
                meta, _ = cached("meta:series:%s" % imdb, lambda: cinemeta_meta("series", imdb))
                name = name or meta.get("name")
                n_eps = (meta.get("eps") or {}).get(season)
            except Exception as e:  # name / episode count are optional
                log("name lookup fallita:", e)
        if ep is None:
            items = season_search(imdb or ("tmdb:" + tmdb), name, season, n_eps, imdb, tmdb)
            items = items[:min(to_int(p.get("limit")) or 100, 100)]
            log("search", t, "stagione %s:%d | episodi=%s | restituiti=%d | %d ms"
                % (imdb or tmdb, season, n_eps, len(items), (time.time() - t0) * 1000))
            return items
    year = None
    if kind == "movie" and imdb:
        try:
            meta, _ = cached("meta:movie:%s" % imdb, lambda: cinemeta_meta("movie", imdb))
            name, year = meta.get("name") or name, meta.get("year")
        except Exception as e:  # optional
            log("meta lookup fallita:", e)
    ident = imdb or ("tmdb:" + tmdb)
    path = ("series/%s:%d:%d" % (ident, season, ep)) if kind == "series" else ("movie/%s" % ident)
    streams, hit = cached("st:" + path, lambda: es_streams(path))
    stats = {"no_hash": 0, "dupes": 0, "packs": 0, "no_name": 0, "ita_tagged": 0}
    pack_hashes = set()
    if kind == "series" and ep == 1 and ALLOW_PACKS:
        # fileIdx 0 is ambiguous: a hash that also serves episode 2 is a whole-season torrent
        try:
            nxt, _ = cached("st:series/%s:%d:2" % (ident, season), lambda: es_streams("series/%s:%d:2" % (ident, season)))
            nh = {(x.get("infoHash") or "").lower() for x in nxt}
            pack_hashes = {(x.get("infoHash") or "").lower() for x in streams} & nh
        except Exception as e:
            log("controllo pack ep2 fallito:", repr(e))
    items = build_items(streams, kind, name, season, ep, stats,
                        imdb if (imdb and str(imdb).startswith("tt")) else None, tmdb or None, year,
                        pack_hashes=pack_hashes, n_eps=n_eps)
    if sample:
        items = items[:10]
    limit = to_int(p.get("limit")) or 50
    items = items[:min(limit, 100)]
    log("search", t, path, "| upstream=%d cache=%s | %s | restituiti=%d | %d ms"
        % (len(streams), "HIT" if hit else "miss", stats, len(items), (time.time() - t0) * 1000))
    return items


class Handler(BaseHTTPRequestHandler):
    server_version = "easyjack-torznab/0.1"

    def log_message(self, fmt, *args):  # quiet default access log
        pass

    def reply(self, code, body, ctype="application/xml; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/health":
            return self.reply(200, "ok", "text/plain")
        if u.path.rstrip("/") not in ("/api", ""):
            return self.reply(404, render_error(404, "not found"))
        t = (p.get("t") or "").lower()
        if t == "caps":
            return self.reply(200, render_caps())
        if API_KEY and p.get("apikey") != API_KEY:
            return self.reply(401, render_error(100, "Incorrect user credentials"))
        if t in ("search", "tvsearch", "movie"):
            try:
                return self.reply(200, render_feed(do_search(t, p)))
            except Exception as e:
                log("ERRORE ricerca:", repr(e))
                return self.reply(200, render_error(900, "upstream error: %s" % e))
        return self.reply(200, render_error(202, "No such function"))


if __name__ == "__main__":
    log("easyjack-torznab in ascolto su :%d | upstream=%s | packs=%s | api_key=%s"
        % (PORT, ES_BASE, ALLOW_PACKS, "si" if API_KEY else "no"))
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
