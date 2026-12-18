"""Trimmer: for torrents grabbed from EasyJack, make qBittorrent download only the file(s) Sonarr or
Radarr asked for - like Stremio, which plays one file of a season pack without downloading the rest.

EasyJack remembers, for every torrent it returns, which file holds which episode (Easy Streams says so).
When Sonarr/Radarr add one of those torrents to qBittorrent, every other video file is set to
'do not download'. For a multi-episode release (season search) only the episodes Sonarr still needs
are kept (missing, or better than the file on disk); when those are imported, the queue entries of
the skipped ones are removed, otherwise the download would wait for them forever.
Torrents from other indexers are never touched."""
import re
import time

from . import config, speedcheck, store
from .clients import qbit, radarr, sonarr
from .util import basename, ep_key, event, log

VIDEO = re.compile(r"\.(mkv|mp4|avi|m4v|ts|wmv|mov)$", re.I)
SIDE = re.compile(r"\.(srt|ass|ssa|sub|idx|sup|vtt)$", re.I)
SAMPLE = re.compile(r"(^|[\\/._ -])sample([\\/._ -]|$)", re.I)


def _stem(name):
    return re.sub(r"\.[^.]+$", "", basename(name).lower())


def decide(files, keep_names, mapped_names, multi):
    """Pure decision. files: qBittorrent file list; keep_names / mapped_names: lower-case base names.
    Returns (keep, skip) lists of file indexes; keep is empty when nothing matched (do not touch)."""
    keep, skip, kept_stems = [], [], []
    for i, f in enumerate(files):
        idx, name = f.get("index", i), f["name"]
        bn = basename(name).lower()
        if not VIDEO.search(bn):
            continue
        if bn in keep_names and not SAMPLE.search(name):
            keep.append(idx)
            kept_stems.append(_stem(name))
        elif multi and bn not in mapped_names and not SAMPLE.search(name):
            keep.append(idx)            # unknown file in a pack: keep, to be safe
            kept_stems.append(_stem(name))
        else:
            skip.append(idx)
    if not any(basename(files[i]["name"]).lower() in keep_names for i in range(len(files))):
        return [], []
    for i, f in enumerate(files):
        idx = f.get("index", i)
        if SIDE.search(f["name"]):
            st = _stem(f["name"])
            (keep if any(st.startswith(k) or k.startswith(st) for k in kept_stems) else skip).append(idx)
    return keep, skip


def _needed(rec, files_by_ep):
    """Does Sonarr need this episode of a multi-episode release?"""
    if not rec.get("episodeHasFile"):
        return True, "mancante"
    cur = files_by_ep.get(rec["episodeId"])
    if not cur:
        return True, "file non trovato"
    if (rec.get("customFormatScore") or 0) > (cur.get("customFormatScore") or 0):
        return True, "upgrade punteggio"
    res = lambda q: ((q or {}).get("quality") or {}).get("resolution") or 0
    if res(rec.get("quality")) > res(cur.get("quality")):
        return True, "upgrade risoluzione"
    return False, "gia presente"


def _wanted_episodes(recs):
    by_key = {}
    for r in recs:
        e = r.get("episode") or {}
        if e.get("seasonNumber") is not None and e.get("episodeNumber") is not None:
            by_key[ep_key(e["seasonNumber"], e["episodeNumber"])] = r
    if len(by_key) <= 1:
        return set(by_key), False, {}
    sid = recs[0]["seriesId"]
    ep_files = {f["id"]: f for f in sonarr("episodefile?seriesId=%d" % sid)}
    files_by_ep = {e["id"]: ep_files[e["episodeFileId"]] for e in sonarr("episode?seriesId=%d" % sid)
                   if e.get("episodeFileId") in ep_files}
    want, why = set(), {}
    for k, r in by_key.items():
        ok, reason = _needed(r, files_by_ep)
        why[k] = reason
        if ok:
            want.add(k)
    return want, True, why


def _record(h, name, action, **extra):
    d = dict(action=action, name=name, ts=time.time(), **extra)
    with store._lock:
        store.trims[h] = d
    store.touch()
    return d


def _trim(app, t, recs, info):
    h, name = t["hash"].lower(), t["name"]
    if t["progress"] > config.TRIM_MAX_PROGRESS:
        return _record(h, name, "troppo avanti")
    files = qbit("torrents/files?hash=" + h)
    if sum(1 for f in files if VIDEO.search(f["name"])) < 2:
        return _record(h, name, "file singolo")
    if app is sonarr:
        want, multi, why = _wanted_episodes(recs)
    else:
        want, multi, why = {"movie"}, False, {}
    fmap = info.get("map") or {}
    keep_names = {fmap[k].lower() for k in want if k in fmap}
    if not want:
        return _record(h, name, "nessun episodio necessario")
    if not keep_names:
        return _record(h, name, "file non noto", want=sorted(want))
    keep, skip = decide(files, keep_names, {v.lower() for v in fmap.values()}, multi)
    if not keep:
        return _record(h, name, "nessun file corrispondente", want=sorted(want))
    if not skip:
        return _record(h, name, "tutti necessari", multi=multi)
    log("trimmer [%s] scarico %d file, salto %d%s%s" % (
        name, len(keep), len(skip), " | episodi: " + ", ".join("%s=%s" % kv for kv in sorted(why.items())) if why else "",
        " | DRY_RUN" if config.TRIM_DRY_RUN else ""))
    if not config.TRIM_DRY_RUN:
        qbit("torrents/filePrio", {"hash": h, "id": "|".join(map(str, skip)), "priority": 0})
    event("trimmer", what=name, kept=len(keep), skipped=len(skip), multi=multi)
    return _record(h, name, "trimmed", multi=multi, want=sorted(want), skipped=len(skip))


def _cleanup(app, t, recs, st):
    """Multi-episode release finished and every kept episode imported: remove the leftover queue entries."""
    if t["progress"] < 1 or not t["state"].lower().startswith(("stopped", "paused")):
        return False
    hist = app("history?pageSize=500&eventType=3&downloadId=" + t["hash"].upper())
    imported = set()
    for r in (hist.get("records") if isinstance(hist, dict) else hist) or []:
        e = r.get("episode") or {}
        if e:
            imported.add(ep_key(e["seasonNumber"], e["episodeNumber"]))
        elif r.get("episodeId"):
            imported.add(r["episodeId"])
    keys = {ep_key((r.get("episode") or {}).get("seasonNumber", 0), (r.get("episode") or {}).get("episodeNumber", 0))
            : r["episodeId"] for r in recs}
    want = set(st.get("want") or [])
    if not all(k in imported or keys.get(k) in imported for k in want):
        return False
    log("trimmer [%s] importato: rimuovo %d voci rimaste dalla coda di %s" % (t["name"], len(recs), app.name))
    if not config.TRIM_DRY_RUN:
        app("queue/bulk?removeFromClient=true&blocklist=false&skipRedownload=true", "DELETE",
            {"ids": [r["id"] for r in recs]})
    event("pulizia coda", what=t["name"], entries=len(recs))
    return True


def cycle():
    live = set()
    for app, cat, inc in ((sonarr, config.SONARR_CATEGORY, "includeEpisode=true"),
                          (radarr, config.RADARR_CATEGORY, "includeMovie=true")):
        if not app.enabled or not cat:
            continue
        torrents = [t for t in qbit("torrents/info?category=" + cat) if t["hash"].lower() in store.files]
        live.update(t["hash"].lower() for t in torrents)
        if not torrents:
            continue
        by_hash = {}
        for r in app("queue?pageSize=1000&" + inc)["records"]:
            if r.get("downloadId"):
                by_hash.setdefault(r["downloadId"].lower(), []).append(r)
        for t in torrents:
            h = t["hash"].lower()
            recs = by_hash.get(h)
            if not recs or config.INDEXER_MATCH not in (recs[0].get("indexer") or "").lower():
                continue
            try:
                if config.SPEED_CHECK and speedcheck.check(app, t, recs):
                    continue
            except Exception as e:
                log("controllo velocita [%s] errore: %r" % (t["name"], e))
            if not config.TRIMMER:
                continue
            st = store.trims.get(h)
            try:
                if st is None:
                    if t["state"] in ("metaDL", "forcedMetaDL") or not t.get("size"):
                        continue   # file list not known yet
                    _trim(app, t, recs, store.files[h])
                elif config.TRIM_CLEANUP and st.get("action") == "trimmed" and st.get("multi") \
                        and not st.get("cleaned") and _cleanup(app, t, recs, st):
                    st["cleaned"] = time.time()
                    store.touch()
            except Exception as e:
                log("trimmer [%s] errore: %r" % (t["name"], e))
    speedcheck.forget_missing(live)


def loop():
    log("trimmer=%s controllo velocita=%s (metadati %g min, prova %g min, min %g KB/s, max %g h) | qBittorrent=%s"
        " | categorie %s/%s | ogni %ds%s" % (
        config.TRIMMER, config.SPEED_CHECK, config.SPEED_META_MIN, config.SPEED_GRACE_MIN, config.SPEED_MIN_KBS,
        config.SPEED_MAX_ETA_H, config.QBIT_URL, config.SONARR_CATEGORY, config.RADARR_CATEGORY, config.TRIM_INTERVAL,
        " | DRY_RUN" if config.TRIM_DRY_RUN else ""))
    while True:
        try:
            cycle()
        except Exception as e:
            log("trimmer: ciclo fallito", repr(e))
        time.sleep(config.TRIM_INTERVAL)
