import unittest
from unittest import mock

from tests import helpers  # noqa: F401
from easyjack import config, speedcheck

GB = 1 << 30
NOW = 1_000_000.0


def tor(state="downloading", progress=0.1, size=4 * GB, downloaded=0, added_min=20):
    return {"state": state, "progress": progress, "size": size, "downloaded": downloaded,
            "added_on": NOW - added_min * 60, "hash": "a" * 40, "name": "x"}


class Verdict(unittest.TestCase):
    def setUp(self):
        p = mock.patch.multiple(config, SPEED_META_MIN=5, SPEED_GRACE_MIN=10, SPEED_MIN_KBS=500,
                                SPEED_MAX_ETA_H=3, SPEED_MAX_PROGRESS=0.5)
        p.start()
        self.addCleanup(p.stop)

    def test_no_metadata(self):
        self.assertFalse(speedcheck.verdict(tor("metaDL", 0, 0, added_min=3), None, NOW)[0])
        drop, why, _ = speedcheck.verdict(tor("metaDL", 0, 0, added_min=6), None, NOW)
        self.assertTrue(drop)
        self.assertIn("metadato", why)

    def test_trial_starts_then_slow_is_dropped(self):
        drop, _, sample = speedcheck.verdict(tor(downloaded=100), None, NOW)
        self.assertFalse(drop)
        self.assertEqual(sample, (NOW, 100))
        # 11 minutes later, 50 KB/s on 4 GB -> ETA ~ 20 h
        t = tor(downloaded=100 + 50 * 1024 * 660)
        drop, why, _ = speedcheck.verdict(t, sample, NOW + 660)
        self.assertTrue(drop)
        self.assertIn("troppo lento", why)

    def test_slow_but_small_is_kept(self):
        sample = (NOW, 0)
        t = tor(size=300 * 1024 * 1024, downloaded=200 * 1024 * 660)   # 200 KB/s, 300 MB -> < 1 h
        self.assertFalse(speedcheck.verdict(t, sample, NOW + 660)[0])

    def test_fast_is_kept_and_grace_respected(self):
        sample = (NOW, 0)
        self.assertFalse(speedcheck.verdict(tor(downloaded=0), sample, NOW + 300)[0])   # still in trial
        t = tor(downloaded=2 * 1024 * 1024 * 660)                                       # 2 MB/s
        self.assertFalse(speedcheck.verdict(t, sample, NOW + 660)[0])

    def test_never_past_half_or_when_queued(self):
        self.assertFalse(speedcheck.verdict(tor(progress=0.6), (NOW, 0), NOW + 3600)[0])
        self.assertEqual(speedcheck.verdict(tor(state="queuedDL"), (NOW, 0), NOW + 3600), (False, None, None))
        self.assertEqual(speedcheck.verdict(tor(state="stoppedDL"), (NOW, 0), NOW + 3600), (False, None, None))


if __name__ == "__main__":
    unittest.main()
