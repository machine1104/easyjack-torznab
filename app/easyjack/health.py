"""Torrent health: real seeders/peers from the trackers (UDP BEP 15 and HTTP scrape), so that only
torrents that actually start are returned, best seeded first."""
import random
import re
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait

from . import config, store
from .util import log

UDP_CHUNK, HTTP_CHUNK = 74, 40


def bdecode(data):
    """Minimal bencode decoder (dict keys stay bytes)."""
    def dec(i):
        c = data[i:i + 1]
        if c == b"i":
            j = data.index(b"e", i)
            return int(data[i + 1:j]), j + 1
        if c == b"l":
            out, i = [], i + 1
            while data[i:i + 1] != b"e":
                v, i = dec(i)
                out.append(v)
            return out, i + 1
        if c == b"d":
            out, i = {}, i + 1
            while data[i:i + 1] != b"e":
                k, i = dec(i)
                v, i = dec(i)
                out[k] = v
            return out, i + 1
        j = data.index(b":", i)
        n = int(data[i:j])
        return data[j + 1:j + 1 + n], j + 1 + n
    return dec(0)[0]


def udp_scrape(tracker, hashes):
    m = re.match(r"udp://([^:/]+):(\d+)", tracker)
    if not m:
        return {}
    addr, out = (m.group(1), int(m.group(2))), {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
        sk.settimeout(config.SCRAPE_TIMEOUT)
        tid = random.getrandbits(32)
        sk.sendto(struct.pack(">QII", 0x41727101980, 0, tid), addr)
        r = sk.recv(2048)
        if len(r) < 16 or struct.unpack(">II", r[:8]) != (0, tid):
            return {}
        conn = r[8:16]
        for i in range(0, len(hashes), UDP_CHUNK):
            chunk = hashes[i:i + UDP_CHUNK]
            tid = random.getrandbits(32)
            sk.sendto(conn + struct.pack(">II", 2, tid) + b"".join(bytes.fromhex(h) for h in chunk), addr)
            r = sk.recv(8 + 12 * len(chunk) + 64)
            if len(r) < 8 or struct.unpack(">II", r[:8]) != (2, tid):
                continue
            for j, h in enumerate(chunk):
                if len(r) >= 20 + 12 * j:
                    se, _, le = struct.unpack(">III", r[8 + 12 * j:20 + 12 * j])
                    out[h] = (se, le)
    return out


def http_scrape(tracker, hashes):
    if not re.match(r"https?://", tracker) or "/announce" not in tracker:
        return {}
    url = tracker.replace("/announce", "/scrape", 1)
    out = {}
    for i in range(0, len(hashes), HTTP_CHUNK):
        chunk = hashes[i:i + HTTP_CHUNK]
        q = "&".join("info_hash=" + urllib.parse.quote(bytes.fromhex(h), safe="") for h in chunk)
        req = urllib.request.Request(url + ("&" if "?" in url else "?") + q, headers={"User-Agent": "qBittorrent/5.0"})
        with urllib.request.urlopen(req, timeout=config.SCRAPE_TIMEOUT) as r:
            d = bdecode(r.read(1 << 20))
        for k, v in (d.get(b"files") or {}).items() if isinstance(d, dict) else []:
            if isinstance(v, dict) and len(k) == 20:
                out[k.hex()] = (int(v.get(b"complete", 0)), int(v.get(b"incomplete", 0)))
    return out


def _one(tracker, hashes):
    try:
        return (udp_scrape if tracker.startswith("udp://") else http_scrape)(tracker, hashes)
    except Exception:
        return {}


def counts(releases):
    """{hash: (seeders, leechers)} for the releases (max over all trackers asked, cached).
    Hashes no tracker answered for are missing from the result."""
    if not config.SCRAPE or not releases:
        return {}
    now, res, todo = time.time(), {}, {}
    with store._lock:
        for r in releases:
            c = store.scrape.get(r["hash"])
            if c and c[0] > now:
                if c[1] is not None:
                    res[r["hash"]] = (c[1], c[2])
            else:
                todo[r["hash"]] = r
    if not todo:
        return res
    by_tracker = {t: set(todo) for t in config.FAST_TRACKERS}
    if config.SCRAPE_OWN_TRACKERS:
        for h, r in todo.items():
            for t in r.get("trackers") or []:
                by_tracker.setdefault(t, set()).add(h)
    best = {}
    t0 = time.time()
    pool = ThreadPoolExecutor(max_workers=max(1, min(config.SCRAPE_WORKERS, len(by_tracker))))
    jobs = [pool.submit(_one, t, sorted(hs)) for t, hs in by_tracker.items()]
    done, late = wait(jobs, timeout=config.SCRAPE_BUDGET)   # slow trackers do not hold the search
    pool.shutdown(wait=False, cancel_futures=True)
    for j in done:
        for h, (se, le) in j.result().items():
            if h in todo:
                ps, pl = best.get(h, (0, 0))
                best[h] = (max(ps, se), max(pl, le))
    with store._lock:
        for h in todo:
            v = best.get(h)
            store.scrape[h] = [now + (config.SCRAPE_TTL if v else 300), v[0] if v else None, v[1] if v else None]
    store.touch()
    res.update(best)
    log("tracker: %d torrent su %d tracker (%d in ritardo), risposta per %d | %d ms"
        % (len(todo), len(by_tracker), len(late), len(best), (time.time() - t0) * 1000))
    return res


def apply(releases, stats=None):
    """Attach seeders/peers, drop torrents that would not start, best seeded first."""
    stats = stats if stats is not None else {}
    c = counts(releases)
    out = []
    for r in releases:
        v = c.get(r["hash"])
        if v is None and r.get("seeders_hint") is not None:   # trackers silent: trust the addon's count
            v = (int(r["seeders_hint"]), 0)
            stats["seed_da_addon"] = stats.get("seed_da_addon", 0) + 1
        if v is None:
            if config.SCRAPE and config.UNKNOWN_SEEDERS != "keep":
                stats["scartati_sconosciuti"] = stats.get("scartati_sconosciuti", 0) + 1
                continue
            se, le = (config.UNKNOWN_AS, 0)
        else:
            se, le = v
            if se < config.MIN_SEEDERS:
                stats["scartati_senza_seed"] = stats.get("scartati_senza_seed", 0) + 1
                continue
        r["seeders"], r["peers"] = se, se + le
        out.append(r)
    out.sort(key=lambda r: r["seeders"], reverse=True)
    return out
