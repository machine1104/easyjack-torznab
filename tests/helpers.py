import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
os.environ.setdefault("STATE_FILE", os.path.join(tempfile.mkdtemp(), "state.json"))

FLAG_IT, FLAG_GB = "\U0001F1EE\U0001F1F9", "\U0001F1EC\U0001F1E7"


def stream(h, filename, idx=0, size=1 << 30, ita=True, trackers=("udp://tracker.example:1337/announce",)):
    return {"infoHash": h, "fileIdx": idx,
            "description": "\U0001F4C1 %s\n\U0001F5E3 %s / %s \U0001F4BE 1.00 GB" % (filename, FLAG_IT if ita else "", FLAG_GB),
            "behaviorHints": {"filename": filename, "videoSize": size},
            "sources": ["dht:" + h] + ["tracker:" + t for t in trackers]}


def h(n):
    return ("%040x" % n)
