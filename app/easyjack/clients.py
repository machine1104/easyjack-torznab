"""Sonarr / Radarr / qBittorrent API clients."""
import json
import urllib.error
import urllib.parse
import urllib.request

from . import config


class Arr:
    def __init__(self, name, url, key):
        self.name, self.url, self.key = name, url, key

    @property
    def enabled(self):
        return bool(self.url and self.key)

    def __call__(self, path, method="GET", body=None, timeout=60):
        req = urllib.request.Request(self.url + "/api/v3/" + path.lstrip("/"), method=method,
                                     headers={"X-Api-Key": self.key, "Accept": "application/json",
                                              "Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
        return json.loads(raw.decode("utf-8", "replace")) if raw else None


sonarr = Arr("Sonarr", config.SONARR_URL, config.SONARR_KEY)
radarr = Arr("Radarr", config.RADARR_URL, config.RADARR_KEY)


class QBit:
    def __init__(self):
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())

    def __call__(self, path, data=None):
        url = config.QBIT_URL + "/api/v2/" + path
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        for attempt in (1, 2):
            try:
                req = urllib.request.Request(url, data=body, headers={"Referer": config.QBIT_URL})
                with self._opener.open(req, timeout=30) as r:
                    raw = r.read()
                return json.loads(raw) if raw[:1] in (b"[", b"{") else raw.decode()
            except urllib.error.HTTPError as e:
                if e.code == 403 and attempt == 1 and config.QBIT_USER:
                    self._opener.open(urllib.request.Request(
                        config.QBIT_URL + "/api/v2/auth/login", headers={"Referer": config.QBIT_URL},
                        data=urllib.parse.urlencode({"username": config.QBIT_USER,
                                                     "password": config.QBIT_PASS}).encode()), timeout=30)
                    continue
                raise


qbit = QBit()
