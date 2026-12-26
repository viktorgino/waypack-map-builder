"""An invented village, from the data of OpenStreetMap to the index: extract.py and index.py together"""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from waypack import house_list, normaliser

# In the middle of Wales, so that it is inside of the region. One step is about 100 m.
LAT, LNG, STEP = 52.3, -3.6, 0.001


class Data:
    """Writes the XML of OpenStreetMap"""

    def __init__(self):
        self.objects = {"node": [], "way": [], "relation": []}

    def _add(self, kind, attributes, content, tags):
        number = len(self.objects[kind]) + 1
        tags = "".join(f'<tag k="{key.replace("__", ":")}" v="{value}"/>' for key, value in tags.items())
        self.objects[kind].append(f'<{kind} id="{number}" version="1" {attributes}>{content}{tags}</{kind}>')
        return number

    def node(self, y, x, **tags):
        return self._add("node", f'lat="{LAT + y * STEP:.6f}" lon="{LNG + x * STEP:.6f}"', "", tags)

    def way(self, points, **tags):
        nodes = [self.node(*point) for point in points]
        if points[0] == points[-1]:
            nodes[-1] = nodes[0]
        return self._add("way", "", "".join(f'<nd ref="{node}"/>' for node in nodes), tags)

    def relation(self, members, **tags):
        content = "".join(f'<member type="{kind}" ref="{ref}" role="{role}"/>' for kind, ref, role in members)
        return self._add("relation", "", content, tags)

    def write(self, path):
        text = "\n".join(entry for entries in self.objects.values() for entry in entries)
        path.write_text(f'<osm version="0.6">\n{text}\n</osm>\n', encoding="utf-8")


def square(y, x, size):
    return [(y, x), (y, x + size), (y + size, x + size), (y + size, x), (y, x)]


def village():
    data = Data()
    data.node(0, 0, place="town", name="Testford", name__cy="Rhyd y Prawf", population="5000")
    hill = data.node(12, 0, place="suburb", name="Hill")
    data.node(300, 0, place="village", name="Far Away")  # 33 km
    # in the country a district is a part of its village, and one that is far from everything has no town
    data.node(312, 0, place="neighbourhood", name="Far Corner")
    data.node(150, 0, place="neighbourhood", name="Nowhere")
    # a county whose border isn't complete because the extract ends there, and its neighbour
    corners = [(40, -20), (-20, -20), (-20, 20), (40, 20)]
    lines = [data.way(corners[i : i + 2], boundary="administrative") for i in range(3)]
    shire = {"boundary": "administrative", "admin_level": "6"}
    data.relation([("way", line, "outer") for line in [*lines, 997]], type="boundary", name="Testshire", **shire)
    data.relation([("way", line, "outer") for line in [lines[0], 997, 998]], type="boundary", name="Othershire", **shire)
    data.node(5000, 0, place="village", name="Another country")
    # the name of the relation is on none of the nodes, and it has a hole in its middle
    outer = data.way(square(50, 50, 4))
    inner = data.way(square(51, 51, 2))
    data.relation([("way", outer, "outer"), ("way", inner, "inner")], type="multipolygon", place="hamlet", name="Ring")
    # the same district again, only its names are new
    names = {"name": "Hyll", "name__cy": "Bryn"}
    data.relation([("node", hill, "label"), ("way", outer, "outer")], type="boundary", place="suburb", **names)
    # the lines of this one aren't closed, and the next one has a line that isn't in the extract
    line = data.way([(80, 80), (80, 82), (82, 82)])
    data.relation([("way", line, "outer")], type="multipolygon", place="locality", name="Unfinished")
    data.relation([("way", line, "outer"), ("way", 999, "outer")], type="multipolygon", place="locality", name="Cut")
    data.way([(-3, 0), (3, 0)], highway="residential", name="St David's Road", old_name="Mill Lane")
    data.way([(3, 0), (6, 0)], highway="residential", name="St David's Road", old_name="Upper Row",
             name__cy="Heol Ddewi")  # fmt: skip
    data.way([(0, -5), (0, 5)], highway="primary", ref="A 3;B12")
    data.way([(-3, 1), (3, 1)], highway="service", name="Back Lane")
    data.way(square(1, 0.3, 0.1), building="yes", addr__housenumber="7", addr__street="St David's Road",
             addr__city="Testford", addr__postcode="LD1 1AA")  # fmt: skip
    data.node(2, 0.3, addr__housenumber="9a", addr__street="St David’s Road", addr__city="Testford")
    data.node(2, 0.4, addr__housenumber="11", addr__postcode="LD1 1AB")  # the street is only a guess
    data.node(2, 0.5, addr__housenumber="7")  # it is there already
    data.node(2, 9, addr__housenumber="13")  # no street near it
    data.way([(-9, 0), (-9, 5)], highway="proposed", name="Test Bypass")
    data.way(square(150, 3, 1), natural="coastline", name="Nowhere Island")
    # an area with the same name as its node, the names of both are kept
    data.node(-15, 0, place="island", name="Eye", name__cy="Ynys", alt_name="Ey;Eyot")
    data.way(square(-16, -1, 2), place="island", name="Eye", name__cy="Yr Ynys", alt_name="Eyot;Oogh", old_name="Eia")
    data.way([(700, 0), (700, 3)], highway="residential", name="Lonely Road")  # 78 km to the nearest place
    data.node(1, 0.4, amenity="cafe", name="Café Test", phone="1", opening_hours="24/7")
    data.node(1, 0.5, shop="vacant", name="Gone")
    data.node(1, 0.6, amenity="charging_station", socket__type2="2", socket__type2__output="22kW", socket__type2__note="x",
              motorcar="yes", charge="0.50 GBP/kWh", fuel__diesel="no")  # fmt: skip
    data.node(-1, 0.3, amenity="fuel", fuel__diesel="yes", fuel__other="yes", charge="1", opening_hours="sunrise-sunset")
    data.node(-2, 0.3, amenity="parking", access="private")
    data.way([(20, -5), (20, 0)], highway="motorway", ref="M99")
    exits = data.node(20, 0, highway="motorway_junction", ref="5", name="Test Cross")
    data.objects["way"][-1] = data.objects["way"][-1].replace("</way>", "").replace(
        "<tag", f'<nd ref="{exits}"/><tag', 1) + "</way>"  # fmt: skip
    return data


class Index(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        path = Path(cls.folder.name)
        village().write(path / "village.osm")
        cls.result = path / "search.sqlite"
        for command in (
            ["waypack.extract", path / "village.osm", path / "objects.pickle"],
            ["waypack.index", "gb-wls", "2026010101", path / "objects.pickle", cls.result],
        ):
            subprocess.run([sys.executable, "-m", *command], check=True, stdout=subprocess.DEVNULL)
        cls.db = sqlite3.connect(cls.result)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.folder.cleanup()

    def rows(self, sql, *values):
        return self.db.execute(sql, values).fetchall()

    def find(self, text, kind):
        query = " ".join(f'"{word}"' for word in normaliser.words(text))
        return [row for (row,) in self.rows("select rowid >> 2 from words where words match ? and rowid & 3 = ? "
                                            "order by rowid", query, kind)]  # fmt: skip

    def test_places(self):
        self.assertEqual(
            [("Testford", None, 5000), ("Hill", 1, None), ("Far Away", None, None), ("Far Corner", 3, None),
             ("Nowhere", None, None), ("Ring", None, None), ("Eye", None, None), ("Unfinished", None, None)],
            self.rows("select name, town, population from place order by id"))  # fmt: skip
        # a district has the names of its town as well, in all languages
        self.assertEqual([1, 2], self.find("rhyd prawf", 0))
        self.assertEqual([2], self.find("hill testford", 0))
        self.assertEqual([2], self.find("hyll", 0))
        self.assertEqual([2], self.find("bryn", 0))
        eye = self.find("eye", 0)
        self.assertEqual(1, len(eye))
        for name in ("ynys", "yr ynys", "ey", "eyot", "oogh", "eia"):
            self.assertEqual(eye, self.find(name, 0), name)
        self.assertEqual([("alt_name", "Ey;Eyot;Oogh"), ("cy", "Ynys;Yr Ynys"), ("old_name", "Eia")],
                         self.rows("select lang, name from name where object = ? order by lang", eye[0] * 4))  # fmt: skip
        # the relation is found between its two lines, not in the hole
        [(lat, lng)] = self.rows("select lat, lng from place where name = 'Ring'")
        y, x = (lat / 1e6 - LAT) / STEP, (lng / 1e6 - LNG) / STEP
        self.assertTrue(50 <= y <= 54 and 50 <= x <= 54 and not (51 < y < 53 and 51 < x < 53), (y, x))

    def test_areas(self):
        self.assertEqual([("United Kingdom", None), ("Testshire", 1)], self.rows("select name, parent from area"))
        self.assertEqual([("Testford",), ("Hill",), ("Eye",)],
                         self.rows("select name from place where area = 2 order by id"))  # fmt: skip

    def test_streets(self):
        names = [name for (name,) in self.rows("select name from street order by id")]
        self.assertEqual({"M99", "A 3", "St David's Road", "Back Lane", "Lonely Road"}, set(names))
        self.assertEqual(5, len(names))  # both parts of the road are one street
        # the ones of a town: not the road that is too far away, although no other place is nearer
        listed = [row for (row,) in self.rows("select rowid >> 2 from words where words match ?", '"\ue0011"')]
        self.assertEqual(4, len(listed))
        self.assertNotIn(self.find("lonely", 1)[0], listed)
        [street] = self.find("st davids road testford", 1)
        self.assertEqual([(2,)], self.rows("select count(*) from street_way where street = ?", street))
        # the parts of a street can have different other names
        for name in ("mill lane", "upper row", "heol ddewi"):
            self.assertEqual([street], self.find(name, 1), name)
        self.assertEqual(1, len(self.find("a3", 1)))
        self.assertEqual(1, len(self.find("b12", 1)))

    def test_house_numbers(self):
        [(postcodes, packed, lat, lng)] = self.rows(
            "select postcodes, list, lat, lng from house join street on street = id")  # fmt: skip
        houses = house_list.unpack(packed, (lat, lng), postcodes.split("|"))
        # both ways to write the name are the same street
        # the last one has no street in its address
        self.assertEqual([("7", "LD1 1AA"), ("9a", ""), ("11", "LD1 1AB")], [(n, code) for n, _, code in houses])
        self.assertEqual([("LD1 1AA",)], self.rows("select postcode from street where postcode is not null"))
        self.assertEqual([("LD1 1AA",), ("LD1 1AB",)], self.rows("select shown from postcode"))

    def test_points_of_interest(self):
        found = self.rows("select poi.name, kind.name, tag, street.name, house from poi join kind on kind.id = kind "
                          "left join street on street.id = street order by tag")  # fmt: skip
        self.assertEqual([
            ("Café Test", "poi_cafe", "amenity=cafe", "St David's Road", None),
            (None, "poi_charging_station", "amenity=charging_station", "St David's Road", None),
            (None, "poi_fuel", "amenity=fuel", "St David's Road", None),
            (None, "poi_car_parking", "amenity=parking", "St David's Road", None),
            ("M99 Junction 5", "highway_exit", "highway=motorway_junction", None, None),
        ], found)  # fmt: skip
        self.assertEqual(1, len(self.find("cafe testford", 2)))
        self.assertEqual(1, len(self.find("m99 j5", 2)))
        details = {}
        for tag, key, value in self.rows(
            "select tag, meta.value, detail.value from detail join meta on meta.key = 'detail.' || detail.key "
            "join poi on poi.id = detail.poi join kind on kind.id = poi.kind order by tag"
        ):
            details.setdefault(tag, {})[key] = value
        self.assertEqual({
            "amenity=cafe": {"phone": "1", "opening_hours": "24/7", "hours": "0-10080"},
            "amenity=charging_station": {"socket:type2": "2", "socket:type2:output": "22kW", "plugs": "type2:22",
                                         "motorcar": "yes", "charge": "0.50 GBP/kWh"},
            "amenity=fuel": {"fuel:diesel": "yes", "opening_hours": "sunrise-sunset"},
            "amenity=parking": {"access": "private"},
        }, details)  # fmt: skip


if __name__ == "__main__":
    unittest.main()
