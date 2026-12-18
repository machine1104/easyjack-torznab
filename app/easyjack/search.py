"""Torznab search -> Easy Streams requests -> releases (health-filtered, file maps remembered)."""
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, health, releases, rss, store, upstream
from .clients import radarr, sonarr
from .util import event, log, norm_imdb, to_int


def _parse_query(t, p):
    q = (p.get("q") or "").strip()
    season, ep = to_int(p.get("season")), to_int(p.get("ep"))
    if t == "movie":
        return "movie", q, None, None
    if t == "tvsearch":
        return "series", q, season, ep
    m = re.search(r"^(.+?)\s+S(\d{1,2})E(\d{1,3})\b", q, re.I)
    ms = re.search(r"^(.+?)\s+S(\d{1,2})$", q, re.I)
    if m:
        return "series", m.group(1).strip(), int(m.group(2)), int(m.group(3))
    if ms:   # "Name S02" = whole season
        return "series", ms.group(1).strip(), int(ms.group(2)), None
    return "movie", q, None, None


def _resolve_title(kind, q):
    """Text query -> (imdb, name) through Cinemeta; a trailing year picks the match."""
    ym = re.search(r"\s+((?:19|20)\d{2})$", q)
    year = ym.group(1) if ym else None
    qc = q[:ym.start()] if ym else q
    metas = upstream.search_title(kind, qc)
    if not metas:
        return None, None
    pick = metas[0]
    if year:
        pick = next((m for m in metas if str(m.get("year") or m.get("releaseInfo") or "").startswith(year)), pick)
    return pick.get("imdb_id") or pick.get("id"), pick.get("name")


def _season(ident, name, season, n_eps, imdb, tmdb, stats):
    if not config.SEASON_SEARCH or not n_eps:
        stats["motivo"] = "ricerca stagione disattivata" if not config.SEASON_SEARCH else "episodi sconosciuti"
        return []
    eps = list(range(1, min(n_eps, config.SEASON_MAX_EPS) + 1))

    def fetch(e):
        path = "series/%s:%d:%d" % (ident, season, e)
        skip = () if e <= config.ICV_IN_SEASON else ("IlCorsaroViola",)   # strict request budget there
        try:
            return e, upstream.streams(path, skip)[0]
        except Exception as ex:
            log("stagione: upstream fallito per", path, repr(ex))
            return e, []
    with ThreadPoolExecutor(max_workers=max(1, config.SEASON_WORKERS)) as pool:
        per_ep = dict(pool.map(fetch, eps))
    return releases.season_releases(per_ep, name, season, imdb, tmdb, stats)


def search(t, p):
    """Returns (releases, stats)."""
    t0 = time.time()
    stats = {}
    kind, q, season, ep = _parse_query(t, p)
    imdb, tmdb = norm_imdb(p.get("imdbid")), (p.get("tmdbid") or "").strip() or None
    limit = min(to_int(p.get("limit")) or 100, 100)
    name, label, sample = None, "", False

    if not imdb and not tmdb and not q:   # empty query = RSS / connectivity test
        cats = [int(c) for c in re.findall(r"\d+", p.get("cat") or "")]
        want_tv = t == "tvsearch" or (any(5000 <= c < 6000 for c in cats) and not any(2000 <= c < 3000 for c in cats))
        app = sonarr if want_tv else radarr
        if config.RSS_SIMULATE and app.enabled:
            rels = rss.feed("series" if want_tv else "movie", stats)
            label = "rss " + ("serie" if want_tv else "film")
            return _finish(rels, stats, label, t0, limit, rss_order=True)
        if not config.EMPTY_SAMPLE:
            return [], {"motivo": "ricerca vuota"}
        sample = True
        if want_tv:
            kind, imdb, season, ep, name = "series", config.SAMPLE_SERIES_ID, 1, 1, "Game of Thrones"
        else:
            kind, imdb = "movie", config.SAMPLE_ID
    if not imdb and not tmdb:
        imdb, name = _resolve_title(kind, q)
        if not imdb:
            log("ricerca %r: nessun titolo su Cinemeta" % q)
            return [], {"motivo": "titolo non trovato"}
    ident = imdb or ("tmdb:" + tmdb)
    imdb_tt = imdb if imdb and imdb.startswith("tt") else None
    meta = {}
    if imdb_tt:
        try:
            meta = upstream.meta(kind, imdb_tt)
        except Exception as e:
            log("meta non disponibili:", repr(e))
    name = name or meta.get("name")

    if kind == "series":
        if season is None:
            return [], {"motivo": "serie senza stagione"}
        n_eps = (meta.get("eps") or {}).get(season)
        if ep is None:
            label = "%s S%02d (stagione, %s ep)" % (name or ident, season, n_eps)
            rels = _season(ident, name, season, n_eps, imdb_tt, tmdb, stats)
        else:
            label = "%s S%02dE%02d" % (name or ident, season, ep)
            streams, hit = upstream.streams("series/%s:%d:%d" % (ident, season, ep))
            stats["cache"] = hit
            rels = releases.episode_releases(streams, name, season, ep, imdb_tt, tmdb, stats,
                                             single_files=config.TRIMMER, n_eps=n_eps)
    else:
        label = "%s (%s)" % (name or ident, meta.get("year"))
        streams, hit = upstream.streams("movie/%s" % ident)
        stats["cache"] = hit
        rels = releases.movie_releases(streams, name, meta.get("year"), imdb_tt, tmdb, stats)
    if sample:
        return _finish(rels[:10], stats, "test di connessione", t0, 10, check=False)
    return _finish(rels, stats, label, t0, limit)


def _finish(rels, stats, label, t0, limit, rss_order=False, check=True):
    n_in = len(rels)
    if check:
        rels = health.apply(rels, stats)
    for r in rels:
        r["ts"] = store.first_seen_at(r["hash"])
        if r["files"]:
            store.remember_files(r["hash"], r["kind"], r["files"])
    if rss_order:
        rels.sort(key=lambda r: r["ts"], reverse=True)
    rels = rels[:limit]
    ms = int((time.time() - t0) * 1000)
    log("ricerca %s | trovati=%d restituiti=%d | %s | %d ms" % (label, n_in, len(rels), stats, ms))
    event("ricerca", what=label, found=n_in, returned=len(rels), ms=ms,
          stats={k: v for k, v in stats.items() if k != "cache"})
    return rels, stats
