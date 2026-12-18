"""Speed check: behave like a person - if a torrent grabbed from EasyJack does not start, or crawls,
drop it and let Sonarr/Radarr pick another release.

Rules (all configurable):
- no metadata (file list) SPEED_META_MIN minutes after it was added  -> dropped;
- after a trial of SPEED_GRACE_MIN minutes with metadata, average speed below SPEED_MIN_KBS
  and estimated time left above SPEED_MAX_ETA_H hours                  -> dropped;
- never past SPEED_MAX_PROGRESS, never while qBittorrent keeps it queued or the user paused it.
'Dropped' = removed from the Sonarr/Radarr queue with blocklist and data removal, so the release is
not taken again and a new search starts at once."""
import time

from . import config, store
from .util import event, log

_samples = {}   # hash -> (epoch, downloaded bytes) at the start of the trial

ACTIVE = ("downloading", "stalleddl", "metadl", "forceddl", "forcedmetadl")


def verdict(t, sample, now):
    """Pure decision -> (drop: bool, reason, new_sample)."""
    state = (t.get("state") or "").lower()
    if state not in ACTIVE or t.get("progress", 0) >= config.SPEED_MAX_PROGRESS:
        return False, None, None                       # queued, paused, checking, or far enough
    age = now - (t.get("added_on") or now)
    if state in ("metadl", "forcedmetadl") or not t.get("size"):
        if age > config.SPEED_META_MIN * 60:
            return True, "nessun metadato dopo %d min" % config.SPEED_META_MIN, None
        return False, None, None
    if sample is None:
        return False, None, (now, t.get("downloaded") or 0)   # trial starts now
    elapsed = now - sample[0]
    if elapsed < config.SPEED_GRACE_MIN * 60:
        return False, None, sample
    speed = max(0, (t.get("downloaded") or 0) - sample[1]) / elapsed
    left = (t.get("size") or 0) * (1 - (t.get("progress") or 0))
    eta = left / speed if speed > 0 else float("inf")
    if speed < config.SPEED_MIN_KBS * 1024 and eta > config.SPEED_MAX_ETA_H * 3600:
        return True, "troppo lento: %.0f KB/s in %d min, tempo stimato %s" % (
            speed / 1024, elapsed // 60, ("%.1f h" % (eta / 3600)) if eta != float("inf") else "infinito"), sample
    return False, None, sample


def check(app, t, recs, now=None):
    now = now or time.time()
    h = t["hash"].lower()
    drop, reason, sample = verdict(t, _samples.get(h), now)
    if sample is None:
        _samples.pop(h, None)
    else:
        _samples[h] = sample
    if not drop:
        return False
    log("controllo velocita [%s] scartato (%s): blocklist e nuova ricerca in %s%s"
        % (t["name"], reason, app.name, " | DRY_RUN" if config.TRIM_DRY_RUN else ""))
    if not config.TRIM_DRY_RUN:
        app("queue/bulk?removeFromClient=true&blocklist=true&skipRedownload=false", "DELETE",
            {"ids": [r["id"] for r in recs]})
    _samples.pop(h, None)
    with store._lock:
        store.trims[h] = {"action": "scartato: " + reason, "name": t["name"], "ts": now}
    store.touch()
    event("torrent scartato", what=t["name"], reason=reason)
    return True


def forget_missing(live_hashes):
    for h in [h for h in _samples if h not in live_hashes]:
        _samples.pop(h, None)
