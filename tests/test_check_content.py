"""The checks find what they have to look at. A check that looks at nothing would never fail."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from waypack import check_content
from waypack.vector_tile import Feature

EXTRACT = """<osm version="0.6">
<node id="1" lat="54.1" lon="-4.6"/><node id="2" lat="54.2" lon="-4.6"/><node id="3" lat="54.2" lon="-4.4"/>
<node id="4" lat="54.11" lon="-4.59"/>
<way id="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/></way><way id="2"><nd ref="3"/><nd ref="1"/></way>
<relation id="1"><member type="way" ref="1" role="outer"/><member type="way" ref="2" role="outer"/>
 <tag k="boundary" v="administrative"/><tag k="admin_level" v="6"/><tag k="name" v="Without a centre"/></relation>
<relation id="2"><member type="node" ref="4" role="admin_centre"/><member type="way" ref="9" role="outer"/>
 <tag k="boundary" v="administrative"/><tag k="admin_level" v="8"/><tag k="name" v="With a centre"/></relation>
<relation id="3"><member type="way" ref="1" role="outer"/><member type="way" ref="9" role="outer"/>
 <tag k="boundary" v="administrative"/><tag k="admin_level" v="6"/><tag k="name" v="Cut off"/></relation>
</osm>"""


class Content(unittest.TestCase):
    def test_administrative_areas(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "extract.osm"
            path.write_text(EXTRACT)
            _, _, areas, _ = check_content.read_text(path, [])
        expected = [("6", "Without a centre", (54_150_000, -4_500_000)), ("8", "With a centre", (54_110_000, -4_590_000))]
        self.assertEqual(expected, areas)

    def test_known_roads(self):
        """A road without its network, or with another one, is noticed at each level"""
        network = {14: "gb:primary-route;gb:a-road", 12: "gb:a-road", 10: None}
        tiles = {check_content.tile_of(level, 51.6, -3.3)[0]: level for level in network}
        features = {level: [Feature("street", 2, {"type": "street_n_lanes", "ref": "A470;A48", "network": value or ""}, b"", 1),
                            Feature("street", 2, {"type": "footway"}, b"", 1)] for level, value in network.items()}  # fmt: skip
        checks, output = check_content.Checks(), io.StringIO()
        with (redirect_stdout(output), mock.patch.object(check_content.vector_tile, "features", features.get),
              mock.patch.object(check_content.pmtiles, "Archive") as archive):  # fmt: skip
            archive.tile = lambda level: level
            known = {"places": [["A470", 51.6, -3.3, "A470", "gb:primary-route"], ["Sea", 51.0, -4.5, "A1", "gb:a-road"]]}
            check_content.check_roads(checks, archive, tiles, known)
        self.assertIn("known roads have the right kind of number: 1 of 6", output.getvalue())
        self.assertIn("A470, level 12: {'gb:a-road'} instead of gb:primary-route", output.getvalue())
        self.assertIn("Sea, level 14: no road instead of gb:a-road", output.getvalue())

    def test_nothing_to_check(self):
        """That isn't called ok"""
        checks, output = check_content.Checks(), io.StringIO()
        with redirect_stdout(output):
            for wrong, total in (([], 0), ([], 2), (["a town"], 2)):
                checks.result("towns", wrong, total)
        words = [line.split()[0] for line in output.getvalue().splitlines() if "towns" in line]
        self.assertEqual((["none", "ok", "failed"], ["towns"]), (words, checks.failed))


if __name__ == "__main__":
    unittest.main()
