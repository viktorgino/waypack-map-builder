"""Tilemaker loses no areas and no parts of lines, and the comparison of an extract with its tiles would notice it"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy
import shapely
from test_tiles import Extract, make_tiles

from waypack import lost_areas, pmtiles, vector_tile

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


class Shapes(unittest.TestCase):
    """The small examples of the faults that tilemaker.patch corrects. Tilemaker 3.2.0 fails in each of these tests."""

    def assert_same(self, extract):
        with tempfile.TemporaryDirectory() as folder:
            data, result = make_tiles("im", extract, Path(folder))
            found, pieces, _ = lost_areas.differences(data, pmtiles.Archive(result))
        self.assertGreater(pieces, 0)
        self.assertEqual([], found)

    def test_double_corners(self):
        """
        Two corners that are the same point in the tile, because they are close together or the edge of the tile cuts
        the area there. Then most of the area was taken for a loop. The first one was missing in 82 % of a tile.
        """
        extract = Extract(LAT, LNG)
        extract.field([(54.080301, -4.478512), (54.08243, -4.481897), (54.085063, -4.482422), (54.095337, -4.482373),
                       (54.102, -4.461422), (54.078, -4.466)], landuse="farmland")  # fmt: skip
        self.assert_same(extract)
        extract = Extract(LAT, LNG)
        clearing = square(0.022, 0.022)
        clearing.insert(1, (LAT + 0.022, LNG + 0.022001))
        extract.relation([extract.field(square(0.02, 0.02, 0.01))], inner=[extract.field(clearing)],
                         type="multipolygon", natural="wood")  # fmt: skip
        self.assert_same(extract)

    def test_common_border(self):
        """Two parts of an area with a common border, which goes from one tile to others and back"""
        extract = Extract(LAT, LNG)
        border = [(54.101755, -4.656046), (54.104244, -4.665932), (54.112558, -4.654653)]
        parts = [*border, (54.114472, -4.674478), (54.090405, -4.679118)], [*border, (54.114164, -4.647335), (54.090293, -4.635982)]
        extract.relation([extract.field(part) for part in parts], type="multipolygon", natural="mud")
        self.assert_same(extract)

    def test_long_line(self):
        """A ferry is in all tiles that it goes through"""
        extract, line = Extract(LAT, LNG), shapely.LineString([(-4.7, 54.05), (-4.4, 54.35)])
        extract.way([extract.node(up=lat - LAT - (i + 1) / 1e5, right=lng - LNG) for i, (lng, lat) in enumerate(line.coords)],
                    {"route": "ferry"})  # fmt: skip
        with tempfile.TemporaryDirectory() as folder:
            archive = pmtiles.Archive(make_tiles("im", extract, Path(folder))[1])
        here = {pmtiles.tile_zxy(entry.tile) for entry in archive.entries
                if any(feature.kind == vector_tile.LINE for feature in vector_tile.features(archive.tile(entry)))}  # fmt: skip
        # it is straight on the map, not in degrees
        line = shapely.transform(line, lost_areas.to_units)
        west, north, east, south = (int(value // lost_areas.EXTENT) for value in line.bounds)
        tiles = {(x, y): shapely.transform(lost_areas.TILE, lambda points, tile=(x, y): points + numpy.array(tile) * lost_areas.EXTENT)
                 for x in range(west, east + 1) for y in range(north, south + 1)}  # fmt: skip
        wanted = {(14, *tile) for tile, box in tiles.items() if line.intersection(box).length > 1}
        self.assertGreater(len(wanted), 30)
        self.assertEqual(set(), wanted - here)


class LostAreas(unittest.TestCase):
    FIELDS = (square(0, 0), square(0.001, 0.005), square(0.005, 0, 0.03))

    def compare(self, extract, other, number=None, complete=None):
        """The differences between an extract and the tiles of another one"""
        with tempfile.TemporaryDirectory() as folder:
            data, _ = make_tiles("im", extract, Path(folder))
            _, result = make_tiles("im", other, Path(folder), "other")
            found, pieces, _ = lost_areas.differences(data, pmtiles.Archive(result), number, complete)
        self.assertGreater(pieces, 0)
        return {(what, kind) for _, what, kind, _ in found}

    def test_same(self):
        self.assertEqual(set(), self.compare(region(*self.FIELDS), region(*self.FIELDS)))
        self.assertEqual(set(), self.compare(region(*self.FIELDS), region(*self.FIELDS), 2, shapely.Point(LNG, LAT)))

    def test_different(self):
        """A field is missing, there twice, larger or not in the data. Random tiles say nothing about the last one."""
        missing, everything = ("way 1 is missing or has another shape", "poly_farm"), region(*self.FIELDS)
        self.assertEqual({missing}, self.compare(everything, region(*self.FIELDS[1:])))
        self.assertEqual({("an area is there twice", "poly_farm")},
                         self.compare(everything, region(*self.FIELDS, self.FIELDS[0])))  # fmt: skip
        self.assertEqual({missing, ("an area isn't in the data", "poly_farm")},
                         self.compare(everything, region(square(0, 0, 0.0021), *self.FIELDS[1:])))  # fmt: skip

    def test_missing_tile(self):
        """A field that is alone in its tile is missing, so the map doesn't have the tile at all"""
        here, alone = square(0, 0), square(0.1, 0.1)
        missing = {("way 2 is missing or has another shape", "poly_farm")}
        self.assertEqual(missing, self.compare(region(here, alone), region(here)))
        # Random tiles also come from where the map has to be complete, and most of these 30 are there
        around = shapely.Point(alone[0][::-1]).buffer(0.03)
        self.assertEqual(missing, self.compare(region(here, alone), region(here), 30, around))
        self.assertEqual(set(), self.compare(region(here, alone), region(here, alone), 30, around))

    def test_twice_in_an_area(self):
        """Some parts of an area come twice in the same feature, for example all of them"""
        lines = vector_tile.lines
        with mock.patch.object(vector_tile, "lines", lambda feature: lines(feature) * 2):
            found = self.compare(region(*self.FIELDS), region(*self.FIELDS))
        self.assertEqual({("a part of an area is there twice", kind) for kind in ("poly_farm", "poly_water")}, found)

        def ring(*corners):
            return [*shapely.box(*corners).exterior.coords]

        # the first part, the second one, and how much of the area is there twice
        for first, second, expected in (((0, 0, 100, 100), (50, 0, 150, 100), 5000), ((0, 0, 100, 100), (100, 0, 200, 100), 0),
                                        ((0, 0, 100, 100), (99, 0, 200, 100), 0), ((0, 0, 100, 100), (20, 20, 30, 30), 100),
                                        ((-200, 0, 100, 100), (-100, 0, -10, 100), 0)):  # fmt: skip
            with self.subTest(second=second), mock.patch.object(vector_tile, "lines", lambda _: [ring(*first), ring(*second)]):
                area, twice = lost_areas.shapes_of(None)
                self.assertEqual(expected, twice.area if lost_areas.is_wide(twice) else 0)
                self.assertTrue(area.equals(shapely.box(*first).union(shapely.box(*second)).intersection(lost_areas.TILE)))

    def test_rounding(self):
        """Half a unit on each side isn't a difference, but a corner of the same size is one"""
        area = shapely.box(100, 100, 300, 200)
        self.assertEqual([], lost_areas.compare([("way 1", area)], [shapely.box(99, 99, 299, 199)]))
        cut = shapely.difference(area, shapely.box(280, 180, 300, 200))
        self.assertEqual(2, len(lost_areas.compare([("way 1", area)], [cut])))


if __name__ == "__main__":
    unittest.main()
