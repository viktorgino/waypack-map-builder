"""The comparison of an extract with its tiles notices areas that are lost, cut wrong or there twice"""

import tempfile
import unittest
from pathlib import Path

import shapely
from test_tiles import Extract, make_tiles

from waypack import lost_areas, pmtiles

LAT, LNG = 54.10, -4.60


def square(up, right, size=0.002):
    lat, lng = LAT + up, LNG + right
    return [(lat, lng), (lat, lng + size), (lat + size, lng + size), (lat + size, lng)]


def region(*fields):
    """Some invented fields, a lake with an island, and things that aren't compared"""
    extract = Extract(LAT, LNG)
    for corners in fields:
        extract.field(corners, landuse="farmland")
    lake, island = square(0.02, 0.02, 0.01), square(0.022, 0.022)
    extract.relation([extract.field(lake)], inner=[extract.field(island)], type="multipolygon", natural="water")
    extract.field(square(0.03, 0.03), building="no", highway="primary")
    extract.field(square(0.04, 0.03), unknown="yes")
    return extract


class LostAreas(unittest.TestCase):
    FIELDS = (square(0, 0), square(0.001, 0.005), square(0.005, 0, 0.03))

    def compare(self, extract, other, number=None):
        """The differences between an extract and the tiles of another one"""
        with tempfile.TemporaryDirectory() as folder:
            data, _ = make_tiles("im", extract, Path(folder))
            _, result = make_tiles("im", other, Path(folder), "other")
            found, pieces, _ = lost_areas.differences(data, pmtiles.Archive(result), number)
        self.assertGreater(pieces, 0)
        return {(what, kind) for _, what, kind, _ in found}

    def test_same(self):
        self.assertEqual(set(), self.compare(region(*self.FIELDS), region(*self.FIELDS)))
        self.assertEqual(set(), self.compare(region(*self.FIELDS), region(*self.FIELDS), 2))

    def test_different(self):
        """A field is missing, there twice, larger or not in the data. Random tiles say nothing about the last one."""
        missing, everything = ("way 1 is missing or has another shape", "poly_farm"), region(*self.FIELDS)
        self.assertEqual({missing}, self.compare(everything, region(*self.FIELDS[1:])))
        self.assertEqual({("an area is there twice", "poly_farm")},
                         self.compare(everything, region(*self.FIELDS, self.FIELDS[0])))  # fmt: skip
        self.assertEqual({missing, ("an area isn't in the data", "poly_farm")},
                         self.compare(everything, region(square(0, 0, 0.0021), *self.FIELDS[1:])))  # fmt: skip

    def test_rounding(self):
        """Half a unit on each side isn't a difference, but a corner of the same size is one"""
        area = shapely.box(100, 100, 300, 200)
        self.assertEqual([], lost_areas.compare([("way 1", area)], [shapely.box(99, 99, 299, 199)]))
        cut = shapely.difference(area, shapely.box(280, 180, 300, 200))
        self.assertEqual(2, len(lost_areas.compare([("way 1", area)], [cut])))


if __name__ == "__main__":
    unittest.main()
