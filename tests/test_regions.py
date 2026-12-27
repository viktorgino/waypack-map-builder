"""What differs between countries comes from the list of regions"""

import json
import re
import unittest
import zoneinfo
from datetime import UTC, datetime, timedelta

from waypack import regions
from waypack.check_content import has_networks


class Countries(unittest.TestCase):
    def test_isle_of_man(self):
        """It isn't in the United Kingdom, so it is directly below Europe, and has its own country and postcodes"""
        region = regions.find("im")
        self.assertEqual("europe", region.parent)
        self.assertEqual({"IM": "Isle of Man"}, region.country_names)
        self.assertEqual(["name:en", "name:gv"], region.shown_names)
        for code, is_one in (("IM1 2EE", True), ("IM99 1AN", True), ("IM81AT", True), ("CF10 1EP", False)):
            self.assertEqual(is_one, re.fullmatch(region.postcode, code) is not None, code)

    def test_road_numbers(self):
        """Without rules for its road numbers a country would have no shields, and nobody would notice it"""
        self.assertEqual([], [code for code in regions.load()["countries"] if not has_networks(code)])
        self.assertFalse(has_networks("XX"))

    def test_time_zones(self):
        """Valhalla gets another name for some of them, which has to have the same time"""
        links = json.loads((regions.FOLDER / "regions.json").read_text(encoding="utf-8"))["timezone_links"]
        now = datetime.now(UTC)
        for name, other in links.items():
            zone, same = zoneinfo.ZoneInfo(name), zoneinfo.ZoneInfo(other)
            for week in range(200):
                time = now + timedelta(weeks=week)
                self.assertEqual(time.astimezone(zone).utcoffset(), time.astimezone(same).utcoffset(), name)
        region = regions.find("im")
        self.assertEqual((["Europe/Isle_of_Man"], ["Europe/London"]), (region.timezones, region.routing_timezones))


if __name__ == "__main__":
    unittest.main()
