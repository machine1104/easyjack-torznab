import unittest
from unittest import mock

from tests.helpers import h, stream
from easyjack import config, health, releases, store, upstream


class Merge(unittest.TestCase):
    def setUp(self):
        upstream.streams_cache = upstream.TTLCache()

    def test_merge_by_hash_and_keep_seed_hint(self):
        a = [stream(h(1), "A.S01E01.mkv"), stream(h(2), "B.S01E01.mkv")]
        b = [dict(stream(h(1), "A.S01E01.mkv"), _meta={"seeders": 18}), stream(h(3), "C.S01E01.mkv")]
        answers = {"EasyStreams": a, "IlCorsaroViola": b}

        def fake(name, base, path, per_min=0):
            out = [dict(s) for s in answers[name]]
            for s in out:
                s["_source"] = name
            return out
        with mock.patch.object(config, "SOURCES", [("EasyStreams", "x", 0), ("IlCorsaroViola", "y", 5)]), \
                mock.patch.object(upstream, "_source_streams", fake):
            got, _ = upstream.streams("series/tt1:1:1")
        self.assertEqual([s["infoHash"] for s in got], [h(1), h(2), h(3)])
        self.assertEqual(got[0]["_sources"], ["EasyStreams", "IlCorsaroViola"])
        self.assertEqual(got[0]["_meta"]["seeders"], 18)

    def test_one_source_down_is_not_fatal(self):
        def fake(name, base, path, per_min=0):
            if name == "IlCorsaroViola":
                raise OSError("down")
            return [dict(stream(h(1), "A.S01E01.mkv"), _source=name)]
        with mock.patch.object(config, "SOURCES", [("EasyStreams", "x", 0), ("IlCorsaroViola", "y", 5)]), \
                mock.patch.object(upstream, "_source_streams", fake):
            got, _ = upstream.streams("series/tt1:1:2")
        self.assertEqual(len(got), 1)


class Budget(unittest.TestCase):
    def test_budget_and_cooldown(self):
        upstream._hits.clear(); upstream._cooldown.clear()
        self.assertTrue(all(upstream._take_budget("X", 3) for _ in range(3)))
        self.assertFalse(upstream._take_budget("X", 3))
        self.assertTrue(upstream._take_budget("Y", 0))
        upstream._cooldown["Y"] = 1e12
        self.assertFalse(upstream._take_budget("Y", 0))


class SeedHint(unittest.TestCase):
    def test_hint_from_description_used_when_trackers_silent(self):
        s = stream(h(9), "A.S01E01.mkv")
        s["description"] += "\n\U0001F517 IlCorsaroNero \U0001F465 7"
        st = releases.parse_stream(s)
        self.assertEqual(st["seeders_hint"], 7)
        store.scrape.clear()
        r = releases.episode_releases([s], "A", 1, 1)
        with mock.patch.object(health, "_one", lambda t, hs: {}), mock.patch.object(config, "UNKNOWN_SEEDERS", "drop"):
            out = health.apply(r)
        self.assertEqual(out[0]["seeders"], 7)


if __name__ == "__main__":
    unittest.main()


class TorrentioFormat(unittest.TestCase):
    def test_parse(self):
        s = {"name": "Torrentio 4k", "infoHash": h(7), "fileIdx": 3, "video_size": 4756000000,
             "title": "\U0001F4C1 The.Studio.2025.S01E07-08.2160p.ITA-ENG-G66\n"
                      "\U0001F4C4 The.Studio.S01E07.Casting.2160p-G66.mkv\n"
                      "\U0001F4E6 4.43 GB \U0001F464 2\n\U0001F50D 1337x\n\U0001F50A \U0001F1EC\U0001F1E7 / \U0001F1EE\U0001F1F9"}
        st = releases.parse_stream(s)
        self.assertEqual(st["file"], "The.Studio.S01E07.Casting.2160p-G66.mkv")
        self.assertEqual(st["idx"], 3)
        self.assertEqual(st["size"], 4756000000)
        self.assertEqual(st["seeders_hint"], 2)
        self.assertTrue(st["ita"])
        s["_source"] = "Torrentio"      # Torrentio alone: the flag may be subtitles only
        self.assertFalse(releases.parse_stream(s)["ita"])
        s["_sources"] = ["EasyStreams", "Torrentio"]
        self.assertTrue(releases.parse_stream(s)["ita"])
        del s["video_size"]
        self.assertGreater(releases.parse_stream(s)["size"], 4 * 10 ** 9)
