from tests import helpers  # noqa: F401  (sets sys.path)
import unittest

from easyjack import trimmer


def files(*names):
    return [{"index": i, "name": n} for i, n in enumerate(names)]


PACK = files("Pack/Show.S01E01.mkv", "Pack/Show.S01E02.mkv", "Pack/Show.S01E03.mkv",
             "Pack/Show.S01E02.ita.srt", "Pack/Sample/sample.mkv", "Pack/info.nfo")


class Decide(unittest.TestCase):
    def test_single_episode_keeps_only_its_file_and_subs(self):
        keep, skip = trimmer.decide(PACK, {"show.s01e02.mkv"}, {"show.s01e02.mkv"}, multi=False)
        self.assertEqual(sorted(keep), [1, 3])
        self.assertEqual(sorted(skip), [0, 2, 4])

    def test_multi_keeps_unknown_files(self):
        keep, skip = trimmer.decide(PACK, {"show.s01e01.mkv"}, {"show.s01e01.mkv", "show.s01e02.mkv"}, multi=True)
        self.assertEqual(sorted(keep), [0, 2])           # E03 unknown -> kept
        self.assertEqual(sorted(skip), [1, 3, 4])

    def test_no_match_touches_nothing(self):
        self.assertEqual(trimmer.decide(PACK, {"other.mkv"}, {"other.mkv"}, multi=False), ([], []))


class Needed(unittest.TestCase):
    def test_rules(self):
        q = lambda r: {"quality": {"resolution": r}}
        files_by_ep = {1: {"customFormatScore": 102000, "quality": q(1080)}, 2: {"customFormatScore": 6000, "quality": q(2160)}}
        rec = lambda eid, has, score, res: {"episodeId": eid, "episodeHasFile": has, "customFormatScore": score, "quality": q(res)}
        self.assertEqual(trimmer._needed(rec(3, False, 0, 1080), files_by_ep), (True, "mancante"))
        self.assertEqual(trimmer._needed(rec(1, True, 102000, 1080), files_by_ep), (False, "gia presente"))
        self.assertEqual(trimmer._needed(rec(2, True, 102000, 1080), files_by_ep), (True, "upgrade punteggio"))
        self.assertEqual(trimmer._needed(rec(1, True, 102000, 2160), files_by_ep), (True, "upgrade risoluzione"))


if __name__ == "__main__":
    unittest.main()
