"""All settings come from environment variables (see README / .env.example)."""
import os


def _bool(name, default):
    return os.environ.get(name, "1" if default else "0").strip().lower() in ("1", "true", "yes", "si")


def _int(name, default):
    return int(os.environ.get(name, str(default)))


def _float(name, default):
    return float(os.environ.get(name, str(default)))


def _list(name, default):
    return [x.strip() for x in os.environ.get(name, ",".join(default)).split(",") if x.strip()]


PORT = _int("PORT", 8001)
API_KEY = os.environ.get("API_KEY", "")
STATE_FILE = os.environ.get("STATE_FILE", "/data/state.json")

# --- upstream (Easy Streams addon + Cinemeta)
ES_BASE = os.environ.get("ES_BASE", "https://easystreams.realbestia.com").rstrip("/")
ES_CONFIG = os.environ.get("ES_CONFIG", "").strip("/")
# More Stremio addons with the same stream format, queried together with Easy Streams and merged.
def _addon(name):
    u = os.environ.get(name, "").strip().rstrip("/")
    return u[:-len("/manifest.json")] if u.endswith("/manifest.json") else u


# TORRENTIO_URL = a Torrentio instance with its configuration (e.g. TorrentioITA), everything before /manifest.json.
TORRENTIO_URL = _addon("TORRENTIO_URL")
TORRENTIO_MAX_PER_MIN = _int("TORRENTIO_MAX_PER_MIN", 30)
# ICV_URL = IlCorsaroViola base URL with its configuration segment (everything before /manifest.json).
ICV_URL = _addon("ICV_URL")
# IlCorsaroViola blacklists an IP for minutes after ~8 torrent answers in 60 s - and the IP is shared with
# Stremio at home - so it gets a hard budget; when it is used up the source is skipped, never waited for.
ICV_MAX_PER_MIN = _int("ICV_MAX_PER_MIN", 5)
ICV_IN_SEASON = _int("ICV_IN_SEASON", 2)      # at most this many episodes of a season search go to ICV
ICV_IN_RSS = _bool("ICV_IN_RSS", False)
# (name, base url, max requests per minute or 0 = no limit)
SOURCES = [("EasyStreams", ES_BASE + ("/" + ES_CONFIG if ES_CONFIG else ""), 0)] + \
    ([("Torrentio", TORRENTIO_URL, TORRENTIO_MAX_PER_MIN)] if TORRENTIO_URL else []) + \
    ([("IlCorsaroViola", ICV_URL, ICV_MAX_PER_MIN)] if ICV_URL else [])
CINEMETA = os.environ.get("CINEMETA", "https://v3-cinemeta.strem.io").rstrip("/")
CACHE_TTL = _int("CACHE_TTL", 1800)          # upstream answers with results
EMPTY_TTL = _int("EMPTY_TTL", 300)           # upstream answers without results
META_TTL = _int("META_TTL", 86400)           # Cinemeta titles / episode counts
MIN_INTERVAL = _float("MIN_INTERVAL", 0.7)   # seconds between two upstream calls
UPSTREAM_TIMEOUT = _int("UPSTREAM_TIMEOUT", 40)

# --- results
ALLOW_PACKS = _bool("ALLOW_PACKS", True)      # offer multi-episode torrents in season searches
SEASON_SEARCH = _bool("SEASON_SEARCH", True)  # whole-season searches query every episode
SEASON_WORKERS = _int("SEASON_WORKERS", 4)
SEASON_MAX_EPS = _int("SEASON_MAX_EPS", 40)
SAMPLE_ID = os.environ.get("SAMPLE_ID", "tt0133093")
SAMPLE_SERIES_ID = os.environ.get("SAMPLE_SERIES_ID", "tt0944947")
EMPTY_SAMPLE = _bool("EMPTY_SAMPLE", True)

# --- torrent health: only torrents that really start
FAST_TRACKERS = _list("FAST_TRACKERS", [
    "udp://tracker.opentrackr.org:1337/announce", "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce", "udp://open.demonii.com:1337/announce",
    "udp://exodus.desync.com:6969/announce", "udp://tracker.qu.ax:6969/announce",
    "udp://explodie.org:6969/announce", "udp://tracker.dler.org:6969/announce",
    "udp://open.tracker.cl:1337/announce", "udp://tracker.bittor.pw:1337/announce",
    "http://tracker.opentrackr.org:1337/announce"])
SCRAPE = _bool("SCRAPE", True)                     # ask trackers for real seeders/peers
SCRAPE_OWN_TRACKERS = _bool("SCRAPE_OWN_TRACKERS", True)   # also each torrent's own trackers
SCRAPE_TIMEOUT = _float("SCRAPE_TIMEOUT", 3)
SCRAPE_TTL = _int("SCRAPE_TTL", 1800)
SCRAPE_WORKERS = _int("SCRAPE_WORKERS", 64)
SCRAPE_BUDGET = _float("SCRAPE_BUDGET", 5)       # max seconds spent asking trackers per search
MIN_SEEDERS = _int("MIN_SEEDERS", 1)               # results below this are not returned
UNKNOWN_SEEDERS = os.environ.get("UNKNOWN_SEEDERS", "drop").lower()   # drop | keep (no tracker answered)
UNKNOWN_AS = _int("UNKNOWN_AS", 1)                 # seeders reported for kept unknown torrents
MAX_MAGNET_TRACKERS = _int("MAX_MAGNET_TRACKERS", 30)

# --- Sonarr / Radarr (RSS simulation + trimmer)
SONARR_URL = os.environ.get("SONARR_URL", "").rstrip("/")
SONARR_KEY = os.environ.get("SONARR_KEY", "")
RADARR_URL = os.environ.get("RADARR_URL", "").rstrip("/")
RADARR_KEY = os.environ.get("RADARR_KEY", "")
RSS_SIMULATE = _bool("RSS_SIMULATE", True)
RSS_MAX_FETCH = _int("RSS_MAX_FETCH", 6)
RSS_RECENT_TTL = _int("RSS_RECENT_TTL", 1800)
RSS_OLD_TTL = _int("RSS_OLD_TTL", 21600)
RSS_UPGRADES = _bool("RSS_UPGRADES", True)
RSS_UPGRADE_RECENT_TTL = _int("RSS_UPGRADE_RECENT_TTL", 3600)
RSS_UPGRADE_OLD_TTL = _int("RSS_UPGRADE_OLD_TTL", 86400)

# --- trimmer: download only the file(s) Sonarr/Radarr asked for, like Stremio does
TRIMMER = _bool("TRIMMER", True)
QBIT_URL = os.environ.get("QBIT_URL", "http://host.docker.internal:8081").rstrip("/")
QBIT_USER = os.environ.get("QBIT_USER", "")
QBIT_PASS = os.environ.get("QBIT_PASS", "")
SONARR_CATEGORY = os.environ.get("SONARR_CATEGORY", "sonarr")
RADARR_CATEGORY = os.environ.get("RADARR_CATEGORY", "radarr")
INDEXER_MATCH = os.environ.get("INDEXER_MATCH", "easyjack").lower()   # only grabs from this indexer
TRIM_INTERVAL = _int("TRIM_INTERVAL", 10)
TRIM_MAX_PROGRESS = _float("TRIM_MAX_PROGRESS", 0.5)
TRIM_CLEANUP = _bool("TRIM_CLEANUP", True)
TRIM_DRY_RUN = _bool("TRIM_DRY_RUN", False)

# --- speed check: a torrent from EasyJack that does not start or crawls is dropped (blocklist + new search)
SPEED_CHECK = _bool("SPEED_CHECK", True)
SPEED_META_MIN = _float("SPEED_META_MIN", 5)        # minutes allowed to get the metadata
SPEED_GRACE_MIN = _float("SPEED_GRACE_MIN", 10)     # trial length once downloading
SPEED_MIN_KBS = _float("SPEED_MIN_KBS", 500)        # below this average speed ...
SPEED_MAX_ETA_H = _float("SPEED_MAX_ETA_H", 3)      # ... and with more than this left, it is dropped
SPEED_MAX_PROGRESS = _float("SPEED_MAX_PROGRESS", 0.5)   # never drop past this
