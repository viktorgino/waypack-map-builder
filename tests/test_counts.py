"""A build is compared with an earlier one"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from test_tiles import Extract

from waypack import counts
from waypack.vector_tile import Feature


class Counts(unittest.TestCase):
    before = {
        "download_bytes": {"tiles": 1000},
        "index": {"poi": 5000},
        "points of interest": {"railway=station": 40},
        "attributes": {"street.network": {"10": 300, "14": 900}, "building.min_height": {"14": 3}, "line.toll": {"14": 2},
                       "place.name:cy": {"14": 9}, "place.name:th": {"6": 4, "14": 8}, "place.name:ur": {"14": 9}},
        "tiles": {"street_1_city": {"12": [900, 0], "14": [1000, 800]}, "rare": {"14": [9, 9]}},
    }

    def wrong(self, change):
        now = copy.deepcopy(self.before)
        change(now)
        wrong, total = counts.compare_with_earlier(now, self.before, ["name:cy", "name:en"])
        self.assertEqual(21, total)
        return wrong

    def test_changes(self):
        self.assertEqual([], self.wrong(lambda now: None))
        self.assertEqual([], self.wrong(lambda now: now["tiles"].pop("rare")))
        self.assertEqual([], self.wrong(lambda now: now["index"].update(poi=4100)))
        self.assertEqual(["poi in the index: 0 instead of 5000"], self.wrong(lambda now: now["index"].update(poi=0)))
        self.assertEqual(["railway=station in the index: 0 instead of 40"],
                         self.wrong(lambda now: now["points of interest"].pop("railway=station")))  # fmt: skip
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
        before = {key: value for key, value in self.before.items() if key not in ("points of interest", "attributes")}
        self.assertEqual(([], 8), counts.compare_with_earlier(self.before, before, []))

    def test_file(self):
        found = counts.TileCounts()
        for level, tags in ((14, {"name": "Test Line", "bridge": True}), (14, {}), (12, {"name": "Test Line"})):
            found.add(level, Feature("line", 2, {"type": "rail"} | tags, b"", 4096))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "counts.json"
            counts.write(path, found, {"poi": 7}, {"shop=x": 30}, {"tiles": 5})
            read = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual({"download_bytes": {"tiles": 5}, "index": {"poi": 7}, "points of interest": {"shop=x": 30},
                          "attributes": {"line.bridge": {"14": 1}}, "tiles": {"rail": {"12": [1, 1], "14": [2, 1]}}}, read)  # fmt: skip

    def test_alerts(self):
        """What a driver is told about is counted in the extract as well, so its loss is also noticed in a first build"""
        extract = Extract(54.10, -4.60)
        cameras = [extract.node({"highway": "speed_camera", "maxspeed": "30 mph", "enforcement": "average_speed"})
                   for _ in range(4)]  # fmt: skip
        extract.node({"highway": "speed_camera", "maxspeed": "Variable"})
        for camera in cameras[:3]:
            extract.relation([], nodes={"device": [camera], "from": [extract.node()], "to": [extract.node()]},
                             type="enforcement", enforcement="maxspeed")  # fmt: skip
        extract.relation([], nodes={"device": cameras}, type="enforcement", enforcement="maxspeed")
        for value in ("no", "half", "full"):
            extract.node({"railway": "level_crossing", "crossing:barrier": value})
        extract.node({"railway": "level_crossing"})
        for condition in ("20 mph @ (Mo-Fr 08:30-09:15)", "20 mph @ flashing"):
            extract.line(highway="residential", hazard="school_zone", maxspeed__conditional=condition)
        extract.line(highway="residential", maxspeed__conditional="30 mph @ (Mo-Fr 07:00-19:00)")
        extract.line(railway="rail", service="yard")
        for i in range(4):
            extract.way([extract.node({"railway": "tram_stop"}), extract.node()], {"railway": "light_rail"})
        extract.way([extract.node({"railway": "level_crossing"}), extract.node()], {"railway": "light_rail"})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.osm.pbf"
            extract.write(path)
            expected = counts.of_alerts(path)
        self.assertEqual({"poi.maxspeed": 4, "poi.enforcement": 4, "poi.direction": 3, "poi.barrier": 3, "street.hazard": 2,
                          "street.hours": 1, "line.service": 1, "line.tram": 3}, expected)  # fmt: skip

        found = counts.TileCounts()
        for name in ("maxspeed", "enforcement", "direction"):
            found.add(14, Feature("poi", 1, {"type": "tec_common", name: 1}, b"", 4096))
        found.add(14, Feature("line", 2, {"type": "rail_light", "tram": True}, b"", 4096))
        # one of a few is enough, and one or two can be missing
        self.assertEqual((["poi.barrier: 0 of 3"], 8), counts.compare_alerts(found, expected, 14))
        expected["poi.barrier"], expected["poi.maxspeed"] = 0, 20
        self.assertEqual(["poi.maxspeed: 1 of 20"], counts.compare_alerts(found, expected, 14)[0])


if __name__ == "__main__":
    unittest.main()
