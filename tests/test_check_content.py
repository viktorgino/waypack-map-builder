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
# a border on land that a country and a state share, one of a state only, two at sea, and one that the extract lacks
BORDERS = """<osm version="0.6">
<node id="1" lat="54.1" lon="-4.6"/><node id="2" lat="54.2" lon="-4.6"/><node id="3" lat="54.2" lon="-4.4"/>
<way id="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/></way><way id="2"><nd ref="3"/><nd ref="1"/></way>
<way id="3"><nd ref="1"/><nd ref="3"/><tag k="maritime" v="yes"/></way>
<way id="4"><nd ref="1"/><nd ref="3"/><tag k="natural" v="coastline"/></way>
<relation id="1"><member type="way" ref="1" role=""/><member type="way" ref="3" role=""/><member type="way" ref="4" role=""/>
 <member type="way" ref="9" role=""/><tag k="boundary" v="administrative"/><tag k="admin_level" v="2"/></relation>
<relation id="2"><member type="way" ref="1" role=""/><member type="way" ref="2" role=""/>
 <tag k="boundary" v="administrative"/><tag k="admin_level" v="4"/></relation>
</osm>"""


def number(value):
    """As a tile has it in a geometry, up to 8191"""
    return bytes([value * 2 & 127 | 128, value * 2 >> 7])


class Content(unittest.TestCase):
    def test_administrative_areas(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "extract.osm"
            path.write_text(EXTRACT)
            areas = check_content.read_text(path, [])[2]
        expected = [("6", "Without a centre", (54_150_000, -4_500_000)), ("8", "With a centre", (54_110_000, -4_590_000))]
        self.assertEqual(expected, areas)

    def test_borders(self):
        """Each one on land has to be at its place, with the right type"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "extract.osm"
            path.write_text(BORDERS)
            borders = check_content.read_text(path, [])[4]
        self.assertEqual([("border_country", 1, (54_200_000, -4_600_000)), ("border_state", 2, (54_100_000, -4_600_000))],
                         borders)  # fmt: skip

        def check(kind):
            """With a tile that has the borders as a line of this type through its middle, from the west to the east"""
            tile, x, y = check_content.tile_of(14, 54.2, -4.6)
            geometry = bytes([9]) + number(0) + number(round(y * 4096)) + bytes([10]) + number(4096) + number(0)
            feature = Feature("line", 2, {"type": kind}, geometry, 4096)
            archive, checks, output = mock.Mock(), check_content.Checks(), io.StringIO()
            archive.header = mock.Mock(south=530_000_000, north=550_000_000, west=-50_000_000, east=-40_000_000)
            with redirect_stdout(output), mock.patch.object(check_content.vector_tile, "features", lambda _: [feature]):
                check_content.check_borders(checks, archive, {tile: None}, [*borders, ("border_state", 5, (50_000_000, 0))])
            return output.getvalue()

        self.assertIn("1 of 2", check("border_country"))
        self.assertIn("no border_state at the way 2, 54.10000, -4.60000", check("border_country"))
        self.assertIn("0 of 2", check("border_state"))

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

    def test_lost_areas(self):
        """A few areas can be mapped in a strange way, more than that are a fault of the map"""
        area = (3000, "way 1 is missing or has another shape", "poly_wood", (51_500_000, -3_200_000))
        for count, pieces, word in ((0, 9, "ok"), (3, 9, "ok"), (4, 9, "failed"), (8, 27_000, "ok"), (9, 27_000, "failed")):
            checks, output = check_content.Checks(), io.StringIO()
            with (self.subTest(count, pieces=pieces), redirect_stdout(output),
                  mock.patch.object(check_content.lost_areas, "differences", return_value=([area] * count, pieces, 5))):  # fmt: skip
                check_content.check_lost_areas(checks, None, None, None)
            text = output.getvalue()
            self.assertEqual((word, count), (text.split()[0], text.count("poly_wood at 51.50000, -3.20000: way 1 is missing")))
            self.assertEqual(word == "failed", bool(checks.failed))

    def test_sizes(self):
        """Real maps aren't too large, but they are if their routes aren't compressed. Without a .bin map to compare with"""
        # bytes: the extract, the tiles and the index of the download, the routes with and without compression
        real = {
            "Isle of Man": (5_644_409, 5_224_900, 1_238_126, 3_809_280),
            "Wales": (150_275_882, 124_623_951, 37_451_297, 113_203_200),
        }
        for name, (extract, others, compressed, routes) in real.items():
            for size, expected in ((compressed, []), (routes, ["the download isn't too large"])):
                with self.subTest(name, size=size), tempfile.TemporaryDirectory() as folder:
                    folder = Path(folder)
                    sizes = dict.fromkeys((file for file, _ in check_content.DOWNLOADS.values()), 0)
                    sizes |= {check_content.DOWNLOADS["tiles"][0]: others, check_content.DOWNLOADS["routing"][0]: size}
                    for file, length in (sizes | {"extract": extract}).items():
                        with open(folder / file, "wb") as empty:
                            empty.truncate(length)
                    checks = check_content.Checks()
                    with redirect_stdout(io.StringIO()):
                        check_content.check_sizes(checks, folder, folder / "extract", {})
                    self.assertEqual(expected, checks.failed)

    def test_routes(self):
        """A route with the right length can still be much too fast or too slow"""
        known = {"routes": [["Without a time", 0, 0, 0, 0, 100], ["With one", 0, 0, 0, 0, 100, 60]]}
        for minutes, expected in ((60, []), (43, []), (80, []), (37, ["known routes take the right time"]),
                                  (97, ["known routes take the right time"])):  # fmt: skip
            trip = {"summary": {"length": 100, "time": minutes * 60}, "legs": [{"shape": "", "maneuvers": []}]}
            checks = check_content.Checks()
            with (redirect_stdout(io.StringIO()), mock.patch.object(check_content, "points_of", return_value=[]),
                  mock.patch.object(check_content, "ask_valhalla", side_effect=[[{"trip": trip}] * 2, []])):  # fmt: skip
                check_content.check_routes(checks, None, None, known)
            self.assertEqual(expected, checks.failed, minutes)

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
