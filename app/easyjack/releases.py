"""Turn Easy Streams 'streams' into Torznab releases (title, size, magnet, file map)."""
import re
import urllib.parse

from . import config
from .util import basename, ep_key, human_size, norm

VIDEO_EXT = re.compile(r"\.(mkv|mp4|avi|m4v|ts|wmv|mov)$", re.I)
EP_TAG = re.compile(r"S\d{1,2}E\d{1,3}|(?<![A-Za-z0-9])\d{1,2}x\d{2,3}(?![0-9])", re.I)
ITA_FLAG = "\U0001F1EE\U0001F1F9"


def pack_title(title, last, first=1):
    """Present a multi-episode torrent as S01E<first>-E<last>."""
    # (?<![A-Za-z0-9]) instead of \b so that "Name_S02E01_Title" is matched too
    t = re.sub(r"(?<![A-Za-z0-9])S(\d{1,2})E\d{1,3}(?:-?E\d{1,3})?(?![0-9])",
               lambda m: "S%sE%02d-E%02d" % (m.group(1), first, last), title, count=1, flags=re.I)
    if t == title:  # "2x01" style
        t = re.sub(r"(?<![A-Za-z0-9])(\d{1,2})x\d{2,3}(?![0-9])",
                   lambda m: "S%02dE%02d-E%02d" % (int(m.group(1)), first, last), title, count=1)
    return re.sub(r"(S\d{1,2}E\d{2}-E\d{2})\s*-\s*[^\[\]]+?(?=\s*\[)", r"\1", t)


def category_ids(kind, title):
    t = title.lower()
    q = "UHD" if re.search(r"2160|\b4k\b|uhd", t) else "HD" if re.search(r"1080|720|\bhd\b", t) else "SD"
    if kind == "movie":
        return [2000, {"UHD": 2045, "HD": 2040, "SD": 2030}[q]]
    cats = [5000, {"UHD": 5045, "HD": 5040, "SD": 5030}[q]]
    if re.search(r"\b(jap|jpn|anime)\b", t):
        cats.append(5070)
    return cats


def parse_stream(s):
    """The fields we use from one Easy Streams stream, or None if it is not a usable torrent."""
    h = (s.get("infoHash") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{40}", h):
        return None
    bh = s.get("behaviorHints") or {}
    desc = s.get("description") or s.get("title") or ""
    fn = bh.get("filename") or ""
    if not fn:
        m = re.search(r"\U0001F4C4\s*(.+?)\s*(?:\n|$)", desc) or re.search(r"\U0001F4C1\s*(.+?)\s+(?:\U0001F3A5|\U0001F4FA|\U0001F39E|\U0001F3A7|\U0001F50A|"
                      r"\U0001F5E3|\U0001F4BE|\U0001F50D)", desc)
        fn = m.group(1) if m else ""
    if not fn:
        return None
    # size: Easy Streams "💾 2.1 GB", Torrentio "📦 4.43 GB"
    m = re.search(r"(?:\U0001F4BE|\U0001F4E6)\s*([\d.,]+\s*(?:TB|GB|MB))", desc)
    trackers = [x[8:] for x in s.get("sources") or [] if isinstance(x, str) and x.startswith("tracker:")]
    hint = (s.get("_meta") or {}).get("seeders")
    if hint is None:
        hm = re.search(r"(?:\U0001F465|\U0001F464)\s*(\d+)", desc)   # "👥 18" / Torrentio "👤 18"
        hint = int(hm.group(1)) if hm else None
    srcs = s.get("_sources") or ([s["_source"]] if s.get("_source") else [])
    # Torrentio's flags also count subtitle languages: there the 🇮🇹 flag is not proof of Italian audio
    # (the release name still is, see make_title)
    ita = ITA_FLAG in desc and not (srcs and all(x == "Torrentio" for x in srcs))
    return {"hash": h, "file": basename(fn), "idx": s.get("fileIdx"),
            "size": int(bh.get("videoSize") or s.get("video_size") or 0) or human_size(m.group(1) if m else ""),
            "ita": ita, "trackers": trackers, "seeders_hint": hint, "sources": srcs}


def make_title(st, kind, name, season=None, ep=None, year=None):
    title = VIDEO_EXT.sub("", st["file"])
    if kind == "series" and name and season is not None and ep is not None and not EP_TAG.search(title):
        title = "%s S%02dE%02d %s" % (name, season, ep, title)
    if name and norm(name) not in norm(title):   # help Sonarr/Radarr match the official title
        clean = name.replace(":", " ")
        title = ("%s%s %s" % (clean, (" (%s)" % year) if year else "", title)) if kind == "movie" \
            else "%s %s" % (clean, title)
    if st["ita"] and not re.search(r"\bITA(LIAN[OA]?)?\b|\bMULTI\b", title, re.I):
        title += " ITA"
    return title


def magnet(h, title, trackers):
    seen, trs = set(), []
    for t in list(trackers) + config.FAST_TRACKERS:   # the torrent's own trackers first
        if t not in seen:
            seen.add(t)
            trs.append(t)
    return "magnet:?xt=urn:btih:%s&dn=%s%s" % (
        h, urllib.parse.quote(title),
        "".join("&tr=" + urllib.parse.quote(t, safe="") for t in trs[:config.MAX_MAGNET_TRACKERS]))


def release(st, kind, title, size, imdb=None, tmdb=None, season=None, episodes=None, file_map=None):
    return {"hash": st["hash"], "title": title, "size": size, "kind": kind, "season": season,
            "episodes": episodes or [], "imdb": imdb, "tmdb": tmdb, "trackers": st["trackers"],
            "seeders_hint": st.get("seeders_hint"), "sources": st.get("sources") or [],
            "magnet": magnet(st["hash"], title, st["trackers"]), "cats": category_ids(kind, title),
            "files": file_map or {}}


def episode_releases(streams, name, season, ep, imdb=None, tmdb=None, stats=None, single_files=True, n_eps=None):
    """Single-episode search. With single_files (trimmer on) every torrent - also a season pack -
    is offered as this one episode with the size of its file: the trimmer then makes qBittorrent
    download only that file, as Stremio does. Without it, packs are labelled with the season length."""
    stats = stats if stats is not None else {}
    out, seen = [], set()
    for s in streams:
        st = parse_stream(s)
        if not st or st["hash"] in seen:
            stats["scartati_stream"] = stats.get("scartati_stream", 0) + 1
            continue
        seen.add(st["hash"])
        is_pack = st["idx"] not in (None, 0)
        if is_pack and not single_files and not config.ALLOW_PACKS:
            stats["pack_esclusi"] = stats.get("pack_esclusi", 0) + 1
            continue
        title = make_title(st, "series", name, season, ep)
        if is_pack and not single_files:
            title = pack_title(title, n_eps or ep)
        out.append(release(st, "series", title, st["size"], imdb, tmdb, season, [ep],
                           {ep_key(season, ep): st["file"]}))
    return out


def season_releases(per_ep, name, season, imdb=None, tmdb=None, stats=None):
    """Whole-season search: per_ep = {episode: streams}. A torrent returned for two or more episodes
    is a pack, listed once as S01E<first>-E<last> with the episodes it was actually returned for."""
    stats = stats if stats is not None else {}
    seen_in, parsed = {}, {}
    for e in sorted(per_ep):
        for s in per_ep[e] or []:
            st = parse_stream(s)
            if not st:
                continue
            seen_in.setdefault(st["hash"], {})
            seen_in[st["hash"]].setdefault(e, st)
    packs, singles = [], []
    for h, by_ep in seen_in.items():
        eps = sorted(by_ep)
        first_st = by_ep[eps[0]]
        fmap = {ep_key(season, e): by_ep[e]["file"] for e in eps}
        if len(eps) > 1:
            if not config.ALLOW_PACKS:
                continue
            title = pack_title(make_title(first_st, "series", name, season, eps[0]), eps[-1], eps[0])
            size = sum(by_ep[e]["size"] for e in eps)
            packs.append(release(first_st, "series", title, size, imdb, tmdb, season, eps, fmap))
        else:
            title = make_title(first_st, "series", name, season, eps[0])
            singles.append(release(first_st, "series", title, first_st["size"], imdb, tmdb, season, eps, fmap))
    stats["pack"], stats["singoli"] = len(packs), len(singles)
    return packs + singles


def movie_releases(streams, name, year, imdb=None, tmdb=None, stats=None):
    stats = stats if stats is not None else {}
    out, seen = [], set()
    for s in streams:
        st = parse_stream(s)
        if not st or st["hash"] in seen:
            stats["scartati_stream"] = stats.get("scartati_stream", 0) + 1
            continue
        seen.add(st["hash"])
        title = make_title(st, "movie", name, year=year)
        out.append(release(st, "movie", title, st["size"], imdb, tmdb, file_map={"movie": st["file"]}))
    return out
