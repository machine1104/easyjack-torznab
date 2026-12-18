"""Simulated RSS feed: Easy Streams has no 'latest releases' list, so the feed is built from what
Sonarr/Radarr are still missing (and, optionally, upgrade candidates), politely and incrementally."""
import calendar
import threading
import time

from . import config, releases, upstream
from .clients import radarr, sonarr
from .util import log

_lock = threading.Lock()
_checked = {}      # path -> (checked_at, streams)
_cands = {}        # kind -> (expires, candidates)


def _epoch(s):
    try:
        return calendar.timegm(time.strptime((s or "")[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0


def _age(ts, now):
    return (now - ts) / 86400.0 if ts else 999


def _missing(kind):
    out, now = [], time.time()
    if kind == "series":
        d = sonarr("wanted/missing?page=1&pageSize=100&sortKey=airDateUtc&sortDirection=descending"
                   "&includeSeries=true&monitored=true")
        for r in d.get("records", []):
            s = r.get("series") or {}
            if not s.get("imdbId") or r.get("seasonNumber") is None or r.get("episodeNumber") is None:
                continue
            out.append({"path": "series/%s:%d:%d" % (s["imdbId"], r["seasonNumber"], r["episodeNumber"]),
                        "kind": "series", "name": s.get("title"), "season": r["seasonNumber"],
                        "ep": r["episodeNumber"], "imdb": s["imdbId"], "year": None,
                        "age_days": _age(_epoch(r.get("airDateUtc")), now)})
    else:
        for m in radarr("movie"):
            if not (m.get("monitored") and not m.get("hasFile") and m.get("isAvailable") and m.get("imdbId")):
                continue
            rel = _epoch(m.get("digitalRelease") or m.get("physicalRelease") or m.get("inCinemas"))
            out.append({"path": "movie/%s" % m["imdbId"], "kind": "movie", "name": m.get("title"),
                        "season": None, "ep": None, "imdb": m["imdbId"],
                        "year": str(m.get("year")) if m.get("year") else None, "age_days": _age(rel, now)})
    return out


def _upgrades(kind):
    """Monitored items whose file is below the profile's custom-format cutoff."""
    out, now = [], time.time()
    if kind == "series":
        profs = {p["id"]: p for p in sonarr("qualityprofile")}
        for s in sonarr("series"):
            pr = profs.get(s.get("qualityProfileId")) or {}
            cutoff = pr.get("cutoffFormatScore") or 0
            if not (s.get("monitored") and s.get("imdbId") and pr.get("upgradeAllowed") and cutoff > 0):
                continue
            for e in sonarr("episode?seriesId=%d&includeEpisodeFile=true" % s["id"]):
                if not (e.get("monitored") and e.get("hasFile")):
                    continue
                if ((e.get("episodeFile") or {}).get("customFormatScore") or 0) >= cutoff:
                    continue
                out.append({"path": "series/%s:%d:%d" % (s["imdbId"], e["seasonNumber"], e["episodeNumber"]),
                            "kind": "series", "name": s.get("title"), "season": e["seasonNumber"],
                            "ep": e["episodeNumber"], "imdb": s["imdbId"], "year": None, "upgrade": True,
                            "age_days": _age(_epoch(e.get("airDateUtc")), now)})
    else:
        profs = {p["id"]: p for p in radarr("qualityprofile")}
        for m in radarr("movie"):
            pr = profs.get(m.get("qualityProfileId")) or {}
            cutoff = pr.get("cutoffFormatScore") or 0
            if not (m.get("monitored") and m.get("hasFile") and m.get("imdbId") and pr.get("upgradeAllowed")
                    and cutoff > 0):
                continue
            files = radarr("moviefile?movieId=%d" % m["id"])
            if ((files[0].get("customFormatScore") if files else None) or 0) >= cutoff:
                continue
            rel = _epoch(m.get("digitalRelease") or m.get("physicalRelease") or m.get("inCinemas"))
            out.append({"path": "movie/%s" % m["imdbId"], "kind": "movie", "name": m.get("title"),
                        "season": None, "ep": None, "imdb": m["imdbId"], "upgrade": True,
                        "year": str(m.get("year")) if m.get("year") else None, "age_days": _age(rel, now)})
    return out


def candidates(kind):
    c = _cands.get(kind)
    if c and c[0] > time.time():
        return c[1]
    out = _missing(kind)
    if config.RSS_UPGRADES:
        have = {x["path"] for x in out}
        try:
            out += [x for x in _upgrades(kind) if x["path"] not in have]
        except Exception as e:
            log("rss: candidati upgrade falliti", repr(e))
    _cands[kind] = (time.time() + 600, out)
    return out


def _ttl(c):
    young = c["age_days"] < 7
    if c.get("upgrade"):
        return config.RSS_UPGRADE_RECENT_TTL if young else config.RSS_UPGRADE_OLD_TTL
    return config.RSS_RECENT_TTL if young else config.RSS_OLD_TTL


def feed(kind, stats):
    """Releases for the RSS feed (not yet health-filtered)."""
    with _lock:
        cands = candidates(kind)
        now = time.time()
        due = [c for c in cands if now - _checked.get(c["path"], (0, None))[0] > _ttl(c)]
        due.sort(key=lambda c: (1 if c.get("upgrade") else 0, _checked.get(c["path"], (0, None))[0]))
        for c in due[:config.RSS_MAX_FETCH]:
            try:
                upstream.streams_cache.put(c["path"], None, 0)   # force a fresh answer
                skip = () if config.ICV_IN_RSS else ("IlCorsaroViola",)
                _checked[c["path"]] = (time.time(), upstream.streams(c["path"], skip)[0])
            except Exception as e:
                log("rss: upstream fallito per", c["path"], repr(e))
        out, seen = [], set()
        for c in cands:
            st = _checked.get(c["path"])
            if not st:
                continue
            if c["kind"] == "series":
                rels = releases.episode_releases(st[1], c["name"], c["season"], c["ep"], c["imdb"], stats=stats,
                                                 single_files=config.TRIMMER)
            else:
                rels = releases.movie_releases(st[1], c["name"], c["year"], c["imdb"], stats=stats)
            for r in rels:
                if r["hash"] not in seen:
                    seen.add(r["hash"])
                    out.append(r)
        nup = sum(1 for c in cands if c.get("upgrade"))
        stats.update(mancanti=len(cands) - nup, upgrade=nup, dovuti=len(due),
                     interrogati=min(len(due), config.RSS_MAX_FETCH))
        return out
