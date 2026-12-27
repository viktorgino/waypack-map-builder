"""What tiles.lua makes of a few invented objects, with the real Tilemaker"""

import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import quoteattr

from waypack import pmtiles, tiles, vector_tile
from waypack.check_content import position_in



class Extract:
    """Invented objects, each one a bit further north than the one before"""

    def __init__(self, lat, lng):
        self._lat, self._lng = lat, lng
        self._nodes, self._ways, self._relations, self._last = [], [], [], 0

    def _tags(self, tags):
        return "".join(f"<tag k={quoteattr(key)} v={quoteattr(value)}/>" for key, value in tags.items())

    def node(self, tags=None, up=0.0, right=0.0):
        """:return: its id"""
        self._last += 1
        lat, lng = round(self._lat + self._last / 1e5 + up, 6), round(self._lng + right, 6)
        self._nodes.append(f'<node id="{self._last}" version="1" lat="{lat}" lon="{lng}">{self._tags(tags or {})}</node>')
        return self._last

    def _way(self, nodes, tags):
        text = "".join(f'<nd ref="{node}"/>' for node in nodes)
        self._ways.append(f'<way id="{len(self._ways) + 1}" version="1">{text}{self._tags(tags)}</way>')
        return len(self._ways)

    def line(self, length=0.01, **tags):
        return self._way([self.node(), self.node(right=length)], {k.replace("__", ":"): v for k, v in tags.items()})

    def area(self, **tags):
        corners = [self.node(), self.node(right=2e-4), self.node(up=2e-4, right=2e-4), self.node(up=2e-4)]
        return self._way([*corners, corners[0]], {k.replace("__", ":"): v for k, v in tags.items()})

    def relation(self, ways, **tags):
        members = "".join(f'<member type="way" ref="{way}" role=""/>' for way in ways)
        number = len(self._relations) + 1
        self._relations.append(f'<relation id="{number}" version="1">{members}{self._tags(tags)}</relation>')

    def write(self, path):
        text = "\n".join(['<osm version="0.6">', *self._nodes, *self._ways, *self._relations, "</osm>"])
        path.with_suffix(".osm").write_text(text, encoding="utf-8")
        subprocess.run(["osmium", "cat", "--no-progress", path.with_suffix(".osm"), "-o", path], check=True)


class Tiles:
    """What becomes of an extract in a region"""

    def __init__(self, region, extract, networks=None):
        """:param networks: another table instead of networks.txt"""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            extract.write(folder / "extract.osm.pbf")
            sea = folder / "sea.geojson"
            sea.write_text('{"type": "FeatureCollection", "features": []}', encoding="utf-8")
            profile = folder / "profile"
            shutil.copytree(tiles.PROFILE, profile)
            if networks is not None:
                (profile / "networks.txt").write_text(networks, encoding="utf-8")
            with open(os.devnull, "w") as nothing, redirect_stdout(nothing), mock.patch.object(tiles, "PROFILE", profile):
                tiles.main(region, folder / "extract.osm.pbf", sea, sea, folder, folder / "tiles.pmtiles")
            archive = pmtiles.Archive(folder / "tiles.pmtiles")
            self.features = [(pmtiles.tile_zxy(entry.tile), feature)
                             for entry in archive.entries for feature in vector_tile.features(archive.tile(entry))]  # fmt: skip

    def tags(self, kind, level=14):
        """The different attributes of the things whose type begins like this"""
        found = [feature.tags for tile, feature in self.features
                 if tile[0] == level and feature.tags["type"].startswith(kind)]  # fmt: skip
        return [dict(tags) for tags in sorted({tuple(sorted(tags.items())) for tags in found})]

    def by_name(self, level=14):
        return {feature.tags["name"]: feature.tags for tile, feature in self.features
                if tile[0] == level and "name" in feature.tags}  # fmt: skip


class Profile(unittest.TestCase):
    """On the Isle of Man, whose languages are English and Manx"""

    @classmethod
    def setUpClass(cls):
        extract = Extract(54.10, -4.60)
        extract.node({"place": "town", "name": "Testford", "name:en": "Testford", "name:gv": "Balley Prowal",
                      "name:fr": "Gué-d'Essai"})  # fmt: skip
        extract.node({"place": "village", "name": "Testham", "name:gv": "Balley Beg", "name:fr": "Hameau"})
        extract.line(highway="primary", name="Test Road", name__gv="Raad Prowal", name__fr="Rue", maritime="yes")
        border = {"boundary": "administrative", "admin_level": "2"}
        cls.lengths = {"country": 0.011, "state": 0.013}
        both, untagged = extract.line(0.011, **border), extract.line(0.013)
        water, coast = extract.line(0.015, **border, maritime="yes"), extract.line(0.015, natural="coastline")
        county, alone = extract.line(0.015, boundary="administrative", admin_level="6"), extract.line(0.015, **border)
        extract.relation([both, water, coast], type="boundary", **border)
        extract.relation([both, untagged, water], type="boundary", boundary="administrative", admin_level="4")
        extract.relation([county], type="boundary", boundary="administrative", admin_level="6")
        extract.relation([alone], type="boundary", boundary="maritime", admin_level="2")
        cls.tiles = Tiles("im", extract)

    def test_borders(self):
        """They come from the relations of countries and states. There are none on water, and none of counties."""
        for name, length in self.lengths.items():
            borders = [(tile, feature) for tile, feature in self.tiles.features
                       if feature.tags["type"] == f"border_{name}"]  # fmt: skip
            self.assertLessEqual({14, 12, 10}, {tile[0] for tile, _ in borders})
            positions = [position_in(tile, x, y, feature.extent)[1] for tile, feature in borders if tile[0] == 14
                         for line in vector_tile.lines(feature) for x, y in line]  # fmt: skip
            self.assertAlmostEqual(-4_600_000, min(positions), delta=20)
            self.assertAlmostEqual(-4_600_000 + length * 1e6, max(positions), delta=20)

    def test_names(self):
        """In the languages of the region, if they are different"""
        [town, village] = self.tiles.tags("town_label")
        self.assertEqual({"type": "town_label_2e4", "name": "Testford", "name:gv": "Balley Prowal"}, town)
        self.assertEqual({"type": "town_label_2e3", "name": "Testham", "name:gv": "Balley Beg"}, village)
        self.assertEqual([{"type": "street_4_city", "name": "Test Road", "name:gv": "Raad Prowal"}],
                         self.tiles.tags("street_4"))  # fmt: skip
        # no names at the levels where levels.txt has none
        self.assertEqual([{"type": "street_4_city"}], self.tiles.tags("street_4", 8))


class Roads(unittest.TestCase):
    # the class of the road, its number in OpenStreetMap, and what the map has
    IN_WALES = [
        ("motorway", "M4", "M4", "gb:motorway"),
        ("motorway_link", "M4", "M4", "gb:motorway"),
        ("motorway", "A48(M)", "A48(M)", "gb:motorway"),
        ("motorway", "M6 Toll", "M6 Toll", "gb:motorway"),
        ("trunk", "A470", "A470", "gb:primary-route"),
        ("primary", "A4061", "A4061", "gb:a-road"),
        ("secondary", "B4265", "B4265", "gb:b-road"),
        ("trunk_link", "B4265", "B4265", "gb:b-road"),
        ("trunk", "A483; A5", "A483;A5", "gb:primary-route;gb:primary-route"),
        # the number of a slip road can be the one of a smaller road
        ("trunk_link", "A470", "A470", None),
        # the class and the number contradict each other
        ("motorway", "A470", "A470", None),
        ("secondary", "A470", "A470", None),
        ("primary", "A470/A48", "A470/A48", None),
        ("tertiary", "C123", "C123", None),
        ("cycleway", "A470", "A470", None),
        ("trunk", ";", None, None),
    ]

    def numbers(self, region, position, roads, networks=None):
        """:param roads: tuples of the class and the numbers in ref and int_ref"""
        extract = Extract(*position)
        for i, (highway, *numbers) in enumerate(roads):
            tags = {key: value for key, value in zip(("ref", "int_ref"), numbers) if value}
            way = extract.line(highway=highway, name=f"Road {i}", **tags)
            extract.relation([way], type="route", route="road", ref=numbers[0].replace(" ", ""), network="XX:any")
        found = Tiles(region, extract, networks).by_name()
        return [(found[f"Road {i}"].get("ref"), found[f"Road {i}"].get("network")) for i in range(len(roads))]

    def test_great_britain(self):
        """The green, white and blue numbers, and nothing where it isn't certain. E roads have no signs."""
        found = self.numbers("gb-wls", (52.10, -3.70), [(*road[:2], "E 30") for road in self.IN_WALES])
        self.assertEqual([road[2:] for road in self.IN_WALES], found)

    def test_isle_of_man(self):
        """No green numbers there"""
        found = self.numbers("im", (54.10, -4.60), [("trunk", "A1"), ("primary", "A2"), ("secondary", "B2"), ("tertiary", "C4")])
        self.assertEqual([("A1", "im:a-road"), ("A2", "im:a-road"), ("B2", "im:b-road"), ("C4", None)], found)

    def test_country_with_european_roads(self):
        """The E number is added if the country has signs with it"""
        rules = "IM motorway A# im:a\nIM motorway,trunk E# e-road\nGB trunk B# gb:b\n"
        roads = [("motorway", "A 8", "E 52;E 54"), ("trunk", "B 10", "E 52"), ("primary", "B 10", "E 52"), ("trunk", "", "E 52")]
        self.assertEqual([("A 8;E 52;E 54", "im:a;e-road;e-road"), ("B 10;E 52", ";e-road"), ("B 10", None), ("E 52", "e-road")],
                         self.numbers("im", (54.10, -4.60), roads, rules))  # fmt: skip

    def test_country_without_rules(self):
        """The network of the route relation with this number, as it is in OpenStreetMap"""
        self.assertEqual([("D 7", "XX:any"), ("D 7;D 8", None)],
                         self.numbers("im", (54.10, -4.60), [("trunk", "D 7"), ("trunk", "D 7;D 8")], ""))  # fmt: skip


if __name__ == "__main__":
    unittest.main()
