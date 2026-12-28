"""The formats that the builder writes itself: what is written can be read again, and what Navit would refuse is found"""

import gzip
import io
import json
import random
import struct
import tarfile
import tempfile
import unittest
from pathlib import Path

import shapely

from waypack import house_list, pmtiles, regions, routing, valhalla_tar
from waypack.projection import tile_box
from waypack.tiles import PROFILE, useful_tiles


class HouseList(unittest.TestCase):
    def test_everything_comes_back(self):
        position = (51_481_600, -3_179_100)
        houses = [
            ("12a", (51_481_610, -3_179_090), "CF10 1AA"),
            ("2", (51_481_590, -3_179_110), ""),
            ("Tŷ Gwyn", (51_481_000, -3_178_000), "CF10 1AB"),
            ("12", (51_481_620, -3_179_300), "CF10 1AA"),
            ("007", (51_481_600, -3_179_100), ""),
            ("1000000", (51_481_600, -3_179_100), ""),
        ]
        houses.sort(key=house_list.sort_key)
        self.assertEqual(["2", "12", "12a"], [house[0] for house in houses[:3]])
        postcodes = ["CF10 1AA", "CF10 1AB"]
        packed = house_list.pack(position, houses, postcodes, {"2"})
        self.assertEqual([(*house, house[0] == "2") for house in houses], house_list.unpack(packed, position, postcodes))
        # an older reader finds the number as well, only the lowest bits of its first byte say what it is
        self.assertEqual(2 << 2 | 2, packed[1])

    def test_letters_cant_be_calculated(self):
        with self.assertRaises(ValueError):
            house_list.pack((0, 0), [("12a", (0, 0), "")], [], {"12a"})

    def test_positions_are_rounded_down_below_zero(self):
        packed = house_list.pack((-5, -5), [("1", (-1, -11), "")], [])
        self.assertEqual([("1", (-10, -20), "", False)], house_list.unpack(packed, (-5, -5), []))

    def test_long_text_isnt_cut_inside_of_a_character(self):
        packed = house_list.pack((0, 0), [("ŷ" * 200, (0, 0), "")], [])
        self.assertEqual("ŷ" * 127, house_list.unpack(packed, (0, 0), [])[0][0])


class PMTiles(unittest.TestCase):
    def write(self, tiles):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.pmtiles"
            pmtiles.write(path, tiles, {"name": "Test"}, (-5, 51, -2, 53), (0, 14))
            archive = pmtiles.Archive(path)
            ret = {entry.tile + i: bytes(archive.tile(entry)) for entry in archive.entries for i in range(entry.run)}
            header = archive.header
            archive.data.close()
            return ret, header

    def test_order_and_equal_tiles(self):
        first = pmtiles.first_tile(14)
        tiles = {0: b"world", first: b"sea", first + 1: b"sea", first + 2: b"land", first + 9: b"sea"}
        read, header = self.write(tiles.items())
        self.assertEqual(tiles, read)
        self.assertEqual((5, 4, 3, 1), (header.addressed, header.entries, header.contents, header.clustered))

    def test_many_tiles_need_several_directories(self):
        choice = random.Random(1)  # so that the directory can't be compressed much
        tiles = {tile: choice.randbytes(choice.randrange(1, 200)) for tile in range(0, 60_000, 2)}
        read, header = self.write(tiles.items())
        self.assertEqual(tiles, read)
        self.assertGreater(header.leaves_length, 0)
        self.assertLessEqual(header.root_offset + header.root_length, 16384)

    def test_numbers_of_tiles(self):
        # from the specification
        for tile, address in ((0, (0, 0, 0)), (1, (1, 0, 0)), (2, (1, 0, 1)), (3, (1, 1, 1)), (4, (1, 1, 0)), (5, (2, 0, 0)),
                              (19078479, (12, 3423, 1763))):  # fmt: skip
            self.assertEqual(address, pmtiles.tile_zxy(tile))


class Tiles(unittest.TestCase):
    def test_empty_tiles(self):
        nothing, something = gzip.compress(b"", mtime=0), gzip.compress(b"x", mtime=0)
        first = pmtiles.first_tile(2)
        contents = {0: nothing, 1: nothing, 2: something, first: something, first + 1: nothing, first + 8: nothing}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.pmtiles"
            pmtiles.write(path, contents.items(), {}, (-180, -85, 180, 85), (0, 2))
            archive = pmtiles.Archive(path)
            outline = shapely.buffer(shapely.centroid(shapely.box(*tile_box(*pmtiles.tile_zxy(first + 8)))), 1)
            # level 1 isn't used, and nobody knows whether something is in the other empty one
            self.assertEqual([0, first, first + 8], [tile for tile, _ in useful_tiles(archive, outline)])
            archive.data.close()

    def test_box(self):
        self.assertEqual((0, 0, 180), tile_box(1, 1, 0)[:3])
        self.assertAlmostEqual(85.0511, tile_box(1, 1, 0)[3], 4)


class RoutingTar(unittest.TestCase):
    @staticmethod
    def tile(level, number, size=1000, dataset=7):
        identity = level | number << 3
        header = struct.pack("<QQ16sQ", identity, 0, b"3.9.3", dataset)
        return header.ljust(size, b"x")

    def write(self, folder, tiles):
        root = Path(folder) / "tiles"
        for name, data in tiles.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        path = Path(folder) / "routing.tar"
        routing.write_tar(root, path)
        return path

    def test_index(self):
        with tempfile.TemporaryDirectory() as folder:
            tiles = {"2/000/815/747.gph": self.tile(2, 815747), "0/003/194.gph": self.tile(0, 3194, 512)}
            path = self.write(folder, tiles)
            read = valhalla_tar.read(path)
            self.assertEqual([(0, 3194, 512), (2, 815747, 1000)], [(t.level, t.number, t.size) for t in read])
            self.assertEqual({("3.9.3", 7)}, {(t.version, t.dataset) for t in read})
            with tarfile.open(path) as tar:
                self.assertEqual(["index.bin", "0/003/194.gph", "2/000/815/747.gph"], tar.getnames())
                self.assertEqual(tiles["0/003/194.gph"], tar.extractfile("0/003/194.gph").read())

    def test_wrong_number_in_a_tile(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, {"0/003/194.gph": self.tile(0, 3195)})
            with self.assertRaises(ValueError):
                valhalla_tar.read(path)

    def test_index_behind_the_end(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "routing.tar"
            index = struct.pack("<QII", 4096, 0 | 3194 << 3, 1 << 20)
            with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as tar:
                entry = tarfile.TarInfo("index.bin")
                entry.size = len(index)
                tar.addfile(entry, io.BytesIO(index))
            with self.assertRaises(ValueError):
                valhalla_tar.read(path)


class Data(unittest.TestCase):
    def test_regions(self):
        list_of_all = json.loads((regions.FOLDER / "regions.json").read_text(encoding="utf-8"))
        groups = {group["id"] for group in list_of_all["groups"]} | {None}
        for group in list_of_all["groups"]:
            self.assertRegex(group["id"], "^[a-z0-9-]{1,40}$")
            self.assertIn("en", group["name"])
            self.assertIn(group.get("parent"), groups)
        for entry in list_of_all["regions"]:
            region = regions.find(entry["id"])
            with self.subTest(region.id):
                self.assertRegex(region.id, "^[a-z0-9-]{1,40}$")
                self.assertIn("en", region.name)
                self.assertIn(region.parent, groups)
                outline = region.outline()
                self.assertEqual("MultiPolygon", outline.geom_type)
                self.assertTrue(shapely.is_valid(outline))
                self.assertLessEqual(shapely.get_num_coordinates(outline), 2000)
                known = region.checks()
                for name, lat, lng in known["towns"]:
                    self.assertTrue(shapely.contains_xy(shapely.buffer(outline, 0.01), lng, lat), name)

    def test_no_two_regions_have_the_same_routing_data(self):
        list_of_all = json.loads((regions.FOLDER / "regions.json").read_text(encoding="utf-8"))
        found = [regions.find(entry["id"]) for entry in list_of_all["regions"]]
        self.assertTrue(all(1 <= region.routing_group <= 99 for region in found))
        numbers = {routing.dataset("2026122401", region, variant) for region in found for variant in routing.VARIANT}
        self.assertEqual(len(found) * len(routing.VARIANT), len(numbers))

    def test_each_type_of_the_rules_has_a_promise(self):
        lines = lambda name: [line.split() for line in (PROFILE / name).read_text(encoding="utf-8").splitlines()
                              if line and not line.startswith("#")]  # fmt: skip
        promised = {line[0] for line in lines("levels.txt")}
        self.assertEqual(set(), {line[-1] for line in lines("rules.txt")} - promised)


if __name__ == "__main__":
    unittest.main()
