import unittest
from unittest import mock

from tests.helpers import h
from easyjack import config, health, store


def rel(n):
    return {"hash": h(n), "trackers": []}


class Bencode(unittest.TestCase):
    def test_scrape_reply(self):
        raw = b"d5:filesd20:" + bytes.fromhex(h(1)) + b"d8:completei12e10:downloadedi3e10:incompletei4eeee"
        d = health.bdecode(raw)
        self.assertEqual(d[b"files"][bytes.fromhex(h(1))][b"complete"], 12)


class Apply(unittest.TestCase):
    def setUp(self):
        store.scrape.clear()

    def test_drop_dead_and_unknown_sort_by_seeders(self):
        answers = {h(1): (0, 5), h(2): (9, 1), h(3): (3, 0)}
        with mock.patch.object(health, "_one", lambda t, hs: {x: answers[x] for x in hs if x in answers}), \
                mock.patch.object(config, "MIN_SEEDERS", 1), mock.patch.object(config, "UNKNOWN_SEEDERS", "drop"):
            stats = {}
            out = health.apply([rel(1), rel(2), rel(3), rel(4)], stats)
        self.assertEqual([r["hash"] for r in out], [h(2), h(3)])
        self.assertEqual((out[0]["seeders"], out[0]["peers"]), (9, 10))
        self.assertEqual(stats, {"scartati_senza_seed": 1, "scartati_sconosciuti": 1})

    def test_keep_unknown(self):
        with mock.patch.object(health, "_one", lambda t, hs: {}), \
                mock.patch.object(config, "UNKNOWN_SEEDERS", "keep"), mock.patch.object(config, "UNKNOWN_AS", 1):
            out = health.apply([rel(5)])
        self.assertEqual(out[0]["seeders"], 1)

    def test_max_over_trackers_and_cache(self):
        calls = []

        def one(t, hs):
            calls.append(t)
            return {h(6): (2, 1)} if "a" in t else {h(6): (7, 0)}
        with mock.patch.object(health, "_one", one), mock.patch.object(config, "FAST_TRACKERS", ["udp://a:1", "udp://b:1"]):
            self.assertEqual(health.counts([rel(6)])[h(6)], (7, 1))
            n = len(calls)
            health.counts([rel(6)])
        self.assertEqual(len(calls), n)   # second time from cache


if __name__ == "__main__":
    unittest.main()
