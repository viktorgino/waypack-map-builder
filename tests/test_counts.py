"""A build is compared with an earlier one"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from waypack import counts


class Counts(unittest.TestCase):
    before = {
        "download_bytes": {"tiles": 1000},
        "index": {"poi": 5000},
        "tiles": {"street_1_city": {"12": [900, 0], "14": [1000, 800]}, "rare": {"14": [9, 9]}},
    }

    def wrong(self, change):
        now = copy.deepcopy(self.before)
        change(now)
        wrong, total = counts.compare_with_earlier(now, self.before)
        self.assertEqual(8, total)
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

    def test_file(self):
        found = counts.TileCounts()
        found.all.update({("rail", 14): 3, ("rail", 12): 2})
        found.named["rail", 14] = 1
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "counts.json"
            counts.write(path, found, {"poi": 7}, {"tiles": 5})
            read = json.loads(path.read_text(encoding="utf-8"))
        expected = {"rail": {"12": [2, 0], "14": [3, 1]}}
        self.assertEqual({"download_bytes": {"tiles": 5}, "index": {"poi": 7}, "tiles": expected}, read)


if __name__ == "__main__":
    unittest.main()
