"""What tiles.lua makes of a few invented objects, with the real Tilemaker"""

import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from waypack import pmtiles, tiles, vector_tile
from waypack.check_content import position_in

# on the Isle of Man, whose languages are English and Manx
EXTRACT = """<osm version="0.6">
<node id="1" version="1" lat="54.10" lon="-4.60"/><node id="2" version="1" lat="54.11" lon="-4.60"/>
<node id="3" version="1" lat="54.12" lon="-4.60"/>
<node id="4" version="1" lat="54.105" lon="-4.61"><tag k="place" v="town"/><tag k="name" v="Testford"/>
 <tag k="name:en" v="Testford"/><tag k="name:gv" v="Balley Prowal"/><tag k="name:fr" v="Ville"/></node>
<way id="1" version="1"><nd ref="1"/><nd ref="2"/><tag k="boundary" v="administrative"/><tag k="admin_level" v="2"/>
</way>
<way id="2" version="1"><nd ref="2"/><nd ref="3"/><tag k="boundary" v="administrative"/><tag k="admin_level" v="2"/>
 <tag k="maritime" v="yes"/></way>
<way id="3" version="1"><nd ref="1"/><nd ref="3"/><tag k="highway" v="primary"/><tag k="name" v="Test Road"/>
 <tag k="name:gv" v="Raad Prowal"/><tag k="maritime" v="yes"/></way>
</osm>"""


class Profile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "extract.osm").write_text(EXTRACT, encoding="utf-8")
            subprocess.run(["osmium", "cat", "--no-progress", folder / "extract.osm", "-o", folder / "extract.osm.pbf"],
                           check=True)  # fmt: skip
            sea = folder / "sea.geojson"
            sea.write_text('{"type": "FeatureCollection", "features": []}', encoding="utf-8")
            with open(os.devnull, "w") as nothing, redirect_stdout(nothing):
                tiles.main("im", folder / "extract.osm.pbf", sea, sea, folder, folder / "tiles.pmtiles")
            archive = pmtiles.Archive(folder / "tiles.pmtiles")
            cls.features = [(pmtiles.tile_zxy(entry.tile), feature)
                            for entry in archive.entries for feature in vector_tile.features(archive.tile(entry))]  # fmt: skip

    def tags(self, kind, level=14):
        found = [feature.tags for tile, feature in self.features
                 if tile[0] == level and feature.tags["type"].startswith(kind)]  # fmt: skip
        return [dict(tags) for tags in sorted({tuple(sorted(tags.items())) for tags in found})]

    def test_no_borders_on_water(self):
        """Only the one on land is there, which ends at 54.11 degrees"""
        borders = [(tile, feature) for tile, feature in self.features if feature.tags["type"] == "border_country"]
        self.assertLessEqual({14, 12, 10}, {tile[0] for tile, _ in borders})
        ends = [position_in(tile, x, y, feature.extent)[0] for tile, feature in borders if tile[0] == 14
                for line in vector_tile.lines(feature) for x, y in line]  # fmt: skip
        self.assertAlmostEqual(54_110_000, max(ends), delta=20)

    def test_names(self):
        """In the languages of the region, if they are different"""
        [town] = self.tags("town_label")
        self.assertEqual({"type": "town_label_2e4", "name": "Testford", "name:gv": "Balley Prowal"}, town)
        [street] = self.tags("street_4")
        self.assertEqual(("Test Road", "Raad Prowal"), (street["name"], street["name:gv"]))
        # no names at the levels where levels.txt has none
        [street] = self.tags("street_4", 8)
        self.assertEqual({"type"}, set(street))


if __name__ == "__main__":
    unittest.main()
