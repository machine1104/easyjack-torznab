import unittest
import xml.etree.ElementTree as ET

from tests.helpers import h, stream
from easyjack import releases, torznab


class Feed(unittest.TestCase):
    def test_valid_xml_with_seeders(self):
        r = releases.episode_releases([stream(h(1), "Show & Co.S01E01.mkv")], "Show & Co", 1, 1, "tt123")[0]
        r.update(seeders=4, peers=9, ts=0)
        root = ET.fromstring(torznab.feed([r]))
        ns = {"t": "http://torznab.com/schemas/2015/feed"}
        attrs = {a.get("name"): a.get("value") for a in root.iter("{%s}attr" % ns["t"])}
        self.assertEqual(attrs["seeders"], "4")
        self.assertEqual(attrs["peers"], "9")
        self.assertEqual(attrs["imdbid"], "tt123")
        self.assertEqual(root.find("channel/item/guid").text, h(1))

    def test_caps_and_error(self):
        ET.fromstring(torznab.caps())
        self.assertIn('code="100"', torznab.error(100, "x"))


if __name__ == "__main__":
    unittest.main()
