import unittest

from tests.helpers import h, stream
from easyjack import releases


class PackTitle(unittest.TestCase):
    def test_range(self):
        self.assertEqual(releases.pack_title("The.Studio.S01E07.Casting.2160p-G66", 8, 7),
                         "The.Studio.S01E07-E08.Casting.2160p-G66")

    def test_whole_season(self):
        self.assertEqual(releases.pack_title("Show.S02E01.1080p", 24), "Show.S02E01-E24.1080p")

    def test_already_multi(self):
        self.assertEqual(releases.pack_title("Show.S02E05E06.1080p", 6, 5), "Show.S02E05-E06.1080p")

    def test_x_style(self):
        self.assertEqual(releases.pack_title("Fire Force - 2x03 - Una nuova brace [x]", 24),
                         "Fire Force - S02E01-E24 [x]")


class Titles(unittest.TestCase):
    def test_ita_tag_and_name(self):
        st = releases.parse_stream(stream(h(1), "Casting.2160p.WEB-DL.mkv"))
        self.assertEqual(releases.make_title(st, "series", "The Studio", 1, 7), "The Studio S01E07 Casting.2160p.WEB-DL ITA")

    def test_no_double_ita(self):
        st = releases.parse_stream(stream(h(1), "The.Studio.S01E07.ITA.ENG.1080p.mkv"))
        self.assertEqual(releases.make_title(st, "series", "The Studio", 1, 7), "The.Studio.S01E07.ITA.ENG.1080p")

    def test_movie_prefix_year(self):
        st = releases.parse_stream(stream(h(1), "Film.1080p.mkv", ita=False))
        self.assertEqual(releases.make_title(st, "movie", "Il Film", year="2024"), "Il Film (2024) Film.1080p")

    def test_bad_hash_ignored(self):
        self.assertIsNone(releases.parse_stream(stream("xyz", "a.mkv")))


class EpisodeSearch(unittest.TestCase):
    def test_pack_offered_as_single_episode(self):
        rels = releases.episode_releases([stream(h(1), "Show.S01E07.1080p.mkv", idx=6, size=2 << 30)],
                                         "Show", 1, 7, "tt1", single_files=True, n_eps=10)
        self.assertEqual(len(rels), 1)
        r = rels[0]
        self.assertIn("S01E07", r["title"])
        self.assertNotIn("E01-", r["title"])
        self.assertEqual(r["size"], 2 << 30)
        self.assertEqual(r["files"], {"S01E07": "Show.S01E07.1080p.mkv"})

    def test_pack_labelled_without_trimmer(self):
        rels = releases.episode_releases([stream(h(1), "Show.S01E07.1080p.mkv", idx=6)],
                                         "Show", 1, 7, single_files=False, n_eps=10)
        self.assertIn("S01E01-E10", rels[0]["title"])

    def test_magnet_has_own_then_fast_trackers(self):
        r = releases.episode_releases([stream(h(1), "Show.S01E01.mkv")], "Show", 1, 1)[0]
        self.assertIn("tracker.example", r["magnet"])
        self.assertIn("opentrackr", r["magnet"])
        self.assertLess(r["magnet"].index("tracker.example"), r["magnet"].index("opentrackr"))

    def test_dedupe(self):
        s = stream(h(1), "Show.S01E01.mkv")
        self.assertEqual(len(releases.episode_releases([s, s], "Show", 1, 1)), 1)


class SeasonSearch(unittest.TestCase):
    def test_partial_pack_range_and_file_map(self):
        per_ep = {1: [stream(h(1), "Show.S01E01.mkv", size=1)], 2: [stream(h(1), "Show.S01E02.mkv", idx=1, size=2)],
                  3: [stream(h(2), "Show.S01E03.mkv", size=5)], 4: []}
        rels = releases.season_releases(per_ep, "Show", 1, "tt1")
        pack = next(r for r in rels if r["hash"] == h(1))
        single = next(r for r in rels if r["hash"] == h(2))
        self.assertIn("S01E01-E02", pack["title"])
        self.assertEqual(pack["size"], 3)
        self.assertEqual(pack["files"], {"S01E01": "Show.S01E01.mkv", "S01E02": "Show.S01E02.mkv"})
        self.assertEqual(pack["episodes"], [1, 2])
        self.assertIn("S01E03", single["title"])
        self.assertEqual(rels[0]["hash"], h(1))   # packs first


class Categories(unittest.TestCase):
    def test_cats(self):
        self.assertEqual(releases.category_ids("movie", "x 2160p"), [2000, 2045])
        self.assertEqual(releases.category_ids("series", "x 1080p JAP"), [5000, 5040, 5070])


if __name__ == "__main__":
    unittest.main()
