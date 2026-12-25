"""The sea is cut out of a shapefile with areas, here two of them west of Wales and one that is far away"""

import io
import json
import struct
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

import shapely

from waypack import regions, sea, water_part


def record(number, rings):
    points = [point for ring in rings for point in ring]
    x, y = [p[0] for p in points], [p[1] for p in points]
    starts = [sum(map(len, rings[:i])) for i in range(len(rings))]
    data = struct.pack("<i4d2i", 5, min(x), min(y), max(x), max(y), len(rings), len(points))
    data += struct.pack(f"<{len(rings)}i", *starts) + b"".join(struct.pack("<2d", *point) for point in points)
    return struct.pack(">2i", number, len(data) // 2) + data


def square(x, y, size):
    return [(x, y), (x, y + size), (x + size, y + size), (x + size, y), (x, y)]


def write_shapefile(path, shapes):
    header = struct.pack(">i", 9994) + bytes(24) + struct.pack("<2i", 1000, 5) + bytes(64)
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("water/water.shp", header + b"".join(record(i + 1, s) for i, s in enumerate(shapes)))


class Sea(unittest.TestCase):
    def test_cut_out_of_the_world(self):
        shapes = [[square(-4.98, 52.72, 0.03), square(-4.97, 52.73, 0.01)], [square(-4.95, 52.72, 0.03)], [square(100, 0, 1)]]
        with tempfile.TemporaryDirectory() as folder:
            archive, result, pieces = (Path(folder) / name for name in ("water.zip", "sea.geojson", "pieces.geojson"))
            write_shapefile(archive, shapes)
            with redirect_stdout(io.StringIO()):
                sea.main("gb-wls", archive, result, pieces)
            areas, in_pieces = (
                [shapely.geometry.shape(feature["geometry"]) for feature in json.loads(path.read_text(encoding="utf-8"))["features"]]
                for path in (result, pieces)
            )
        # the two areas next to each other are one now, and the island is still there
        [area] = areas
        self.assertTrue(shapely.contains_xy(area, -4.95, 52.745))
        self.assertFalse(shapely.contains_xy(area, -4.965, 52.735))
        outline = shapely.buffer(regions.find("gb-wls").outline(), 2 * sea.OVERLAP)
        self.assertTrue(shapely.contains(outline, area))
        # the pieces overlap, and all together they are the same area
        self.assertGreater(len(in_pieces), 1)
        self.assertGreater(sum(shapely.area(in_pieces)), shapely.area(area) * 1.001)
        self.assertAlmostEqual(0, shapely.area(shapely.symmetric_difference(shapely.union_all(in_pieces), area)), 12)

    def test_only_the_surroundings(self):
        """A part of the water polygons gives the same sea as all of them"""
        # the sea around an island, up to far away, and two areas that don't matter
        shapes = [[square(-9, 50, 8), square(-4.6, 54.1, 0.3)], [square(100, 0, 1)], [square(-3, 53, 0.9)]]
        with tempfile.TemporaryDirectory() as folder:
            whole, part = Path(folder) / "water.zip", Path(folder) / "part.zip"
            write_shapefile(whole, shapes)
            with redirect_stdout(io.StringIO()):
                water_part.main("im", whole, "2026-12-24", part)
                for archive in (whole, part):
                    sea.main("im", archive, archive.with_suffix(".1"), archive.with_suffix(".2"))
            [polygon] = sea.read_polygons(part, (-180, -90, 180, 90))
            self.assertLess(shapely.area(polygon), 2)
            self.assertEqual(1, len(polygon.interiors))
            for result in (".1", ".2"):
                self.assertEqual(whole.with_suffix(result).read_bytes(), part.with_suffix(result).read_bytes())


if __name__ == "__main__":
    unittest.main()
