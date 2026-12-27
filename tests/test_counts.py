"""A build is compared with an earlier one"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from waypack import counts
from waypack.vector_tile import Feature


class Counts(unittest.TestCase):
    before = {
        "download_bytes": {"tiles": 1000},
        "index": {"poi": 5000},
        "attributes": {"street.network": {"10": 300, "14": 900}, "building.min_height": {"14": 3}, "line.toll": {"14": 2},
                       "place.name:cy": {"14": 9}, "place.name:th": {"6": 4, "14": 8}, "place.name:ur": {"14": 9}},
        "tiles": {"street_1_city": {"12": [900, 0], "14": [1000, 800]}, "rare": {"14": [9, 9]}},
    }

    def wrong(self, change):
        now = copy.deepcopy(self.before)
        change(now)
        wrong, total = counts.compare_with_earlier(now, self.before, ["name:cy", "name:en"])
        self.assertEqual(20, total)
        return wrong

    def test_changes(self):
        self.assertEqual([], self.wrong(lambda now: None))
        self.assertEqual([], self.wrong(lambda now: now["tiles"].pop("rare")))
        self.assertEqual([], self.wrong(lambda now: now["index"].update(poi=4100)))
        self.assertEqual(["poi in the index: 0 instead of 5000"], self.wrong(lambda now: now["index"].update(poi=0)))
        self.assertEqual(3, len(self.wrong(lambda now: now["tiles"].pop("street_1_city"))))
        self.assertEqual(["names of street_1_city at level 14: 0 instead of 800"],
                         self.wrong(lambda now: now["tiles"]["street_1_city"].update({"14": [1000, 0]})))  # fmt: skip
        self.assertEqual(1, len(self.wrong(lambda now: now["download_bytes"].update(tiles=1201))))
        self.assertEqual(3, len(self.wrong(lambda now: now["attributes"].pop("street.network"))))
        self.assertEqual(["street.network at level 10: 0 instead of 300"],
                         self.wrong(lambda now: now["attributes"]["street.network"].pop("10")))  # fmt: skip

    def test_rare_attributes(self):
        """Their numbers are so small that all of them could be missing by chance"""
        def without(*names):
            return self.wrong(lambda now: [now["attributes"].pop(name) for name in names])

        self.assertEqual(["building.min_height is gone, there were 3"], without("building.min_height"))
        self.assertEqual([], without("line.toll"))
        # a single language can be missing, but not all of them. The ones of the region don't make up for the others.
        self.assertEqual([], without("place.name:ur"))
        self.assertEqual(["names of towns in other languages: 0 instead of 17"], without("place.name:th", "place.name:ur"))

    def test_without_attributes(self):
        """The first files had none"""
        before = {key: value for key, value in self.before.items() if key != "attributes"}
        self.assertEqual(([], 8), counts.compare_with_earlier(self.before, before, []))

    def test_file(self):
        found = counts.TileCounts()
        for level, tags in ((14, {"name": "Test Line", "bridge": True}), (14, {}), (12, {"name": "Test Line"})):
            found.add(level, Feature("line", 2, {"type": "rail"} | tags, b"", 4096))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "counts.json"
            counts.write(path, found, {"poi": 7}, {"tiles": 5})
            read = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual({"download_bytes": {"tiles": 5}, "index": {"poi": 7}, "attributes": {"line.bridge": {"14": 1}},
                          "tiles": {"rail": {"12": [1, 1], "14": [2, 1]}}}, read)  # fmt: skip


if __name__ == "__main__":
    unittest.main()
