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

from waypack import alerts, pmtiles, tiles, vector_tile
from waypack.projection import position_in


def make_tiles(region, extract, folder, name="tiles"):
    """:return: the paths of the extract and of its tiles, without any sea"""
    data, sea, result = folder / f"{name}.osm.pbf", folder / "sea.geojson", folder / f"{name}.pmtiles"
    facts = folder / "alerts.txt"
    extract.write(data)
    sea.write_text('{"type": "FeatureCollection", "features": []}', encoding="utf-8")
    with open(os.devnull, "w") as nothing, redirect_stdout(nothing):
        alerts.main(region, "2026010101", data, facts)
        tiles.main(region, data, sea, sea, facts, folder, result)
    return data, result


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

    def way(self, nodes, tags):
        text = "".join(f'<nd ref="{node}"/>' for node in nodes)
        self._ways.append(f'<way id="{len(self._ways) + 1}" version="1">{text}{self._tags(tags)}</way>')
        return len(self._ways)

    def line(self, length=0.01, **tags):
        return self.way([self.node(), self.node(right=length)], {k.replace("__", ":"): v for k, v in tags.items()})

    def area(self, **tags):
        corners = [self.node(), self.node(right=2e-4), self.node(up=2e-4, right=2e-4), self.node(up=2e-4)]
        return self.way([*corners, corners[0]], {k.replace("__", ":"): v for k, v in tags.items()})

    def field(self, corners, **tags):
        """An area with these corners, as (latitude, longitude)"""
        nodes = [self.node(up=lat - self._lat - (self._last + 1) / 1e5, right=lng - self._lng) for lat, lng in corners]
        return self.way([*nodes, nodes[0]], tags)

    def relation(self, ways, relations=(), inner=(), nodes=None, **tags):
        """:param nodes: {role: ids}"""
        groups = [("way", ways, ""), ("relation", relations, ""), ("way", inner, "inner"),
                  *(("node", ids, role) for role, ids in (nodes or {}).items())]  # fmt: skip
        members = "".join(f'<member type="{kind}" ref="{member}" role="{role}"/>'
                          for kind, ids, role in groups for member in ids)  # fmt: skip
        number = len(self._relations) + 1
        self._relations.append(f'<relation id="{number}" version="1">{members}{self._tags(tags)}</relation>')
        return number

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
            profile = folder / "profile"
            shutil.copytree(tiles.PROFILE, profile)
            if networks is not None:
                (profile / "networks.txt").write_text(networks, encoding="utf-8")
            with mock.patch.object(tiles, "PROFILE", profile):
                _, result = make_tiles(region, extract, folder)
            archive = pmtiles.Archive(result)
            self.layers = {layer["id"]: (layer["minzoom"], layer["maxzoom"]) for layer in archive.metadata["vector_layers"]}
            self.features = [(pmtiles.tile_zxy(entry.tile), feature)
                             for entry in archive.entries for feature in vector_tile.features(archive.tile(entry))]  # fmt: skip
        for _, feature in self.features:
            for key, value in feature.tags.items():
                if isinstance(value, float):  # with 32 bits, 2.2 is 2.2000000477
                    feature.tags[key] = round(value, 3)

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
                      "name:fr": "Gué-d'Essai", "name:de": "Testford", "name:xx": "Unknown"})  # fmt: skip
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
        # a district that is an area of the country, and a member of its relation
        outline = [extract.node(), extract.node(right=0.016), extract.node(up=0.016, right=0.016), extract.node(up=0.016)]
        district = extract.relation([extract.way([*outline, outline[0]], {})], type="multipolygon", place="village",
                                    boundary="administrative", admin_level="8")  # fmt: skip
        extract.relation([], [district], type="boundary", **border)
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
        """In the languages of the region, towns also in the ones of Navit, if they are different"""
        [town, village] = self.tiles.tags("town_label")
        self.assertEqual({"type": "town_label_2e4", "name": "Testford", "name:gv": "Balley Prowal",
                          "name:fr": "Gué-d'Essai"}, town)  # fmt: skip
        self.assertEqual({"type": "town_label_2e3", "name": "Testham", "name:gv": "Balley Beg"}, village)
        self.assertEqual([{"type": "street_4_city", "name": "Test Road", "name:gv": "Raad Prowal"}],
                         self.tiles.tags("street_4"))  # fmt: skip
        # no names at the levels where levels.txt has none
        self.assertEqual([{"type": "street_4_city"}], self.tiles.tags("street_4", 8))


class Layers(unittest.TestCase):
    def test_levels(self):
        """The file says from which level on it has something in each layer"""
        extract = Extract(54.10, -4.60)
        extract.node({"place": "village", "name": "Testham"})
        extract.node({"addr:housenumber": "1"})
        extract.line(0.05, highway="primary")
        extract.line(0.05, waterway="stream")
        extract.area(building="yes")
        self.assertEqual({"building": (12, 14), "waterway": (8, 14), "street": (2, 14), "place": (8, 14),
                          "housenumber": (14, 14)}, Tiles("im", extract).layers)  # fmt: skip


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

    def test_routes_that_contradict_each_other(self):
        """The order of the relations doesn't decide, there is no network then"""
        extract = Extract(54.10, -4.60)
        for name, networks in (("both", "AB"), ("turned", "BA"), ("three", "ABA"), ("twice", "AA")):
            way = extract.line(highway="trunk", name=name, ref="7")
            for network in networks:
                extract.relation([way], type="route", route="road", ref="7", network=network)
        found = Tiles("im", extract, "").by_name()
        self.assertEqual({"both": None, "turned": None, "three": None, "twice": "A"},
                         {name: tags.get("network") for name, tags in found.items()})  # fmt: skip

    def test_other_facts(self):
        """At level 14 only, except for the number and what is underground"""
        extract = Extract(54.10, -4.60)
        limits = {"30 mph": 48, "20mph": 32, "50": 50, "60 km/h": 60, "none": None, "GB:nsl_single": None, "5 knots": None,
                  "20 mph;30 mph": None, "400": None, "0 mph": None, "walk": None}  # fmt: skip
        lanes = {"2": 2, "19": 19, "0": None, "20": None, "1.5": None, "2;1": None, "0x2": None}
        layers = {"-1": -1, "+1": 1, "5": 5, "-7": -5, "0": None, "-20": None, "0.5": None, "0;1": None}
        for key, values in (("maxspeed", limits), ("lanes", lanes), ("layer", layers)):
            for value in values:
                extract.line(highway="residential", name=f"{key} {value}", **{key: value})
        extract.line(highway="primary", name="All", ref="A1", oneway="-1", toll="yes", bridge="viaduct", tunnel="yes",
                     layer="1", lanes="3", maxspeed="40 mph")  # fmt: skip
        extract.line(highway="primary", name="Roundabout", junction="roundabout", oneway="yes", toll="no", bridge="no")
        tiles = Tiles("im", extract)
        found = tiles.by_name()
        for key, values in (("maxspeed", limits), ("lanes", lanes), ("layer", layers)):
            self.assertEqual(values, {value: found[f"{key} {value}"].get(key) for value in values})
        always = {"type": "street_4_city", "tunnel": True}
        numbers = always | {"ref": "A1", "network": "im:a-road", "name": "All"}
        self.assertEqual(numbers | {"oneway": -1, "toll": True, "bridge": True, "layer": 1, "lanes": 3, "maxspeed": 64},
                         found["All"])  # fmt: skip
        self.assertEqual({"type": "street_4_city", "name": "Roundabout", "roundabout": True, "oneway": 1}, found["Roundabout"])
        self.assertEqual(numbers, tiles.by_name(12)["All"])
        self.assertIn(numbers, tiles.tags("street_4", 10))
        self.assertIn(always, tiles.tags("street_4", 8))

    def test_water_underground(self):
        """Streams in a pipe are in a tunnel, at the lower levels only if it is long. A road isn't in a culvert."""
        extract = Extract(54.10, -4.60)
        for tunnel in ("culvert", "yes", "flooded", "no", "building_passage"):
            extract.line(0.05, waterway="stream", name=tunnel, tunnel=tunnel)
        extract.line(0.05, highway="tertiary", name="road", tunnel="culvert")
        extract.line(0.0003, waterway="stream", name="under a road", tunnel="culvert")  # 20 m
        tiles = Tiles("im", extract)
        for level in (14, 12, 10):
            found = {name for name, tags in tiles.by_name(level).items() if tags.get("tunnel")}
            self.assertEqual({"culvert", "yes", "flooded"} | ({"under a road"} if level == 14 else set()), found)
        self.assertEqual([{"type": "water_stream", "tunnel": True}, {"type": "water_stream"}], tiles.tags("water_stream", 8))


class Buildings(unittest.TestCase):
    """Their heights are in meters. What isn't certain is left out."""

    HEIGHTS = {"12": 12, "7.46": 7.5, "8 m": 8, "2.5m": 2.5, ".5": 0.5, "10,5": 10.5, "30 ft": 9.1, "20'": 6.1, "7' 2": 2.2,
               "6'6\"": 2, "50cm": 0.5, "1,200": None, "approx 10": None, "~10": None, "10-12": None, "3;4": None,
               "2000 m": None, "-4": None, "0": None, "5 storeys": None, "1e2": None, "": None}  # fmt: skip
    LEVELS = {"2": 2, "1.5": 1.5, "1,5": 1.5, "0": None, "-1": None, "201": None, "1e+51": None, "2;3": None, "G": None}
    CLASSES = {"garages": "garage", "semidetached_house": "house", "apartments": "apartments", "warehouse": "industrial",
               "chapel": "church", "yes": None, "retail": None}  # fmt: skip

    def test_buildings(self):
        extract, expected = Extract(54.10, -4.60), []

        def building(result, **tags):
            extract.area(**{"building": "yes"} | tags)
            expected.append({"type": "poly_building"} | {key: value for key, value in result.items() if value is not None})

        for text, value in self.HEIGHTS.items():
            building({"height": value}, height=text)
        for text, value in self.LEVELS.items():
            building({"levels": value}, building__levels=text)
        for text, value in self.CLASSES.items():
            building({"building": value}, building=text)
        building({"height": 20, "min_height": 4, "layer": 1}, height="20", min_height="4 m", layer="1")
        building({"levels": 5, "min_level": 2}, building__levels="5", building__min_level="2")
        building({"min_height": 3.5}, min_height="3.5")
        # one of the two is wrong, so it stands on the ground
        building({"height": 4}, height="4", min_height="20")
        building({"levels": 2}, building__levels="2", building__min_level="2")
        found = Tiles("im", extract).tags("poly_building")
        order = lambda tags: sorted(map(str, tags.items()))  # noqa: E731
        different = [tags for i, tags in enumerate(expected) if tags not in expected[:i]]
        self.assertEqual(sorted(different, key=order), sorted(found, key=order))

    def test_other_things_that_are_buildings(self):
        """They are there as both, because the rules only find what fits best"""
        def found(**tags):
            extract = Extract(54.10, -4.60)
            extract.area(**tags)
            return [tags for tags in Tiles("im", extract).tags("") if not tags["type"].startswith("poi_")]

        building = {"type": "poly_building", "levels": 4}
        self.assertEqual([{"type": "poly_building", "building": "garage"}, {"type": "poly_car_parking"}],
                         found(amenity="parking", building="garage"))  # fmt: skip
        self.assertEqual([building, {"type": "poly_attraction"}],
                         found(tourism="attraction", building="yes", building__levels="4"))  # fmt: skip
        self.assertEqual([building, {"type": "house_number_interpolation_even"}],
                         found(addr__interpolation="even", building="yes", building__levels="4"))  # fmt: skip
        self.assertEqual([{"type": "poly_car_parking"}], found(amenity="parking", building="no"))
        self.assertEqual([{"type": "poly_car_parking"}], found(amenity="parking"))
        # it is a building by both of its tags, but only one
        self.assertEqual([{"type": "poly_building"}], found(amenity="place_of_worship", building="yes"))


if __name__ == "__main__":
    unittest.main()
