"""An invented village, from the data of OpenStreetMap to the index: extract.py and index.py together"""

import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from waypack import check_content, house_list, index, normaliser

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


def addresses():
    """Streets of a town where not every house has a complete address"""
    data = Data()
    data.node(0, 0, place="town", name="Testford", population="5000")
    data.node(200, 0, place="hamlet", name="Llandest")  # its houses have no street
    data.way([(0, 0), (0, 10)], highway="residential", name="Long Street")
    data.way([(0.5, 0), (0.5, 10)], highway="residential", name="Mews")  # 55 m to the north
    data.way([(-20, 0), (-20, 10)], highway="residential", name="Other Street")

    def line(kind, y, *ends, **tags):
        """:param ends: (x, tags of the address)"""
        ends = [data.node(y, x, **address) for x, address in ends]
        content = "".join(f'<nd ref="{node}"/>' for node in ends)
        data._add("way", "", content, {"addr__interpolation": kind} | tags)

    def number(text, street="Long Street", **more):
        return {"addr__housenumber": text, "addr__street": street, **more}

    code = {"addr__postcode": "LD1 1AA"}
    # 2 to 12 over three points. The house 4 has its own point, and 9-11 stands for 10 as well.
    line("even", 0.1, (1, number("2", **code)), (1.6, number("8", **code)), (2.0, number("12")))
    data.node(0.11, 5, **number("4"))
    data.node(0.11, 6, **number("9-11"))
    line("odd", -0.1, (1, number("1")), (2, number("7")), addr__street="Long Street")
    line("3", -0.1, (3, number("100")), (4, number("109")))
    # all of these say nothing: another street, a number that doesn't fit, letters, too close together, too long
    line("even", 0.1, (3, number("20")), (4, number("26", "Other Street")))
    line("even", 0.1, (5, number("31")), (6, number("36")))
    line("alphabetic", 0.1, (6, number("40a")), (7, number("40d")))
    line("all", 0.1, (7, number("50")), (7.1, number("90")))
    line("all", 0.1, (1, number("201")), (9, number("230")))
    # both ends have no street, but the line has one
    line("even", -20.1, (1, {"addr__housenumber": "2"}), (2, {"addr__housenumber": "6"}), addr__street="Other Street")

    # The nearest street is always the Mews here. The postcode, the next house and a relation know it better.
    for i in range(4):
        data.node(0.4, 1 + i, **number(str(60 + i), addr__postcode="LD1 1AB"))
    data.node(0.45, 2.5, addr__housenumber="70", addr__postcode="ld1 1ab")
    data.node(0.4, 7, **number("71"))
    data.node(0.41, 7.1, addr__housenumber="72")
    data.node(0.42, 9, addr__housenumber="73")  # only the Mews is near it
    house = data.node(0.45, 9.5, addr__housenumber="74")
    data.relation([("node", house, "house")], type="associatedStreet", name="Long Street")
    data.node(0.45, 9.9, addr__housenumber="75", addr__substreet="Long Street")
    # the nearest street of most houses with this postcode, and the last one is between two streets
    for i in range(3):
        data.node(0.05, 7.5 + i / 10, addr__housenumber=str(80 + i), addr__postcode="LD1 1AC")
    data.node(0.3, 7.6, addr__housenumber="83", addr__postcode="LD1 1AC")
    # a village is a street of its own, a town isn't
    data.node(200, 0.1, addr__housenumber="5", addr__place="Llandest")
    data.node(0.01, 5.5, addr__housenumber="90", addr__place="Testford")
    data.node(-10, 5, addr__housenumber="91", addr__place="Testford")
    data.node(-10, 7, addr__housenumber="92")

    # The number belongs to the court, not to the street beside it. If the place is the town, it's the other way round.
    data.node(0.1, 8, addr__housenumber="301", addr__place="Test Court", addr__parentstreet="Long Street")
    house = data.node(0.1, 8.1, addr__housenumber="302", addr__place="Test Court")
    data.relation([("node", house, "house")], type="associatedStreet", name="Long Street")
    data.node(-10, 8, addr__housenumber="303", addr__place="Testford", addr__parentstreet="Long Street")
    # a place with this name, but it is 13 km away, and one that isn't a village
    data.node(120, 0, place="neighbourhood", name="The Square")
    data.node(-10, 9, addr__housenumber="1", addr__place="The Square")
    data.node(-10, 10, place="locality", name="Freeport")
    data.node(-10, 10, addr__housenumber="1", addr__place="Freeport")
    # the street of the postcode has a house with this number, and the next street isn't good enough
    data.node(0.45, 3.5, addr__housenumber="60", addr__postcode="LD1 1AB")
    # one street in two places, and the 4 is drawn in the other one
    for x, name in ((5, "West"), (15, "East")):
        data.node(-40, x, place="hamlet", name=name)
        data.way([(-40, x - 4), (-40, x + 4)], highway="residential", name="Twin Road")
    line("even", -40.1, (7, number("2", "Twin Road")), (8, number("8", "Twin Road")))
    data.node(-40.1, 16, **number("4", "Twin Road"))
    # the 12 is drawn as well, only with another name of the street
    line("all", -20.1, (4, number("11", "Other Street")), (5, number("14", "Other Street")))
    data.node(-20.2, 4.33, **number("12", "Other Place"))
    return data


def landmarks():
    data = Data()
    data.node(0, 0, place="town", name="Testford", population="5000")
    data.way(square(100, 0, 3), natural="coastline", name="Gull Rock")
    data.way(square(120, 0, 20), natural="coastline", name="Large Island")
    data.way(square(160, 0, 3), natural="coastline", name="Known Island")
    data.node(161, 1, place="island", name="Known Island")
    data.way([(170, 0), (170, 5)], natural="coastline", name="Long Point")  # not an island
    road = {"highway": "motorway", "ref": "M99"}
    data.way([(20, -20), (20, 0)], **road)
    data.way([(20, 0), (20, 5)], bridge="yes", bridge__name="Test Bridge;Pont y Prawf", **road)
    data.way([(20.2, 0), (20.2, 5)], bridge="yes", bridge__name="Test Bridge;Pont y Prawf", **road)
    data.way([(30, 0), (30, 0.2)], bridge="yes", bridge__name="Small Bridge", highway="track")
    data.way([(32, 0), (32, 0.2)], bridge="yes", bridge__name="Old Bridge", highway="track", wikipedia="en:Old")
    data.way([(33, 0), (33, 0.2)], bridge="yes", bridge__name="Lock Bridge", highway="track", wikidata="Q1")
    data.way([(34, 0), (34, 5)], bridge="yes", bridge__name="Street Bridge", name="Street Bridge",
             highway="residential")  # fmt: skip
    data.way(square(36, 0, 5), man_made="bridge", name="Test Viaduct", name__cy="Traphont y Prawf")
    data.way([(40, 0), (40, 5)], tunnel="yes", tunnel__name="Road Tunnel", highway="primary", ref="A 3")
    data.way([(42, 0), (42, 5)], tunnel="yes", tunnel__name="Rail Tunnel", railway="rail")
    data.way([(43, 0), (43, 5)], tunnel="yes", tunnel__name="Canal Tunnel", waterway="canal")
    # only an outline. Through the second one goes a railway, and a short road crosses it.
    data.way(square(44, 0, 3), man_made="tunnel", name="Outline Tunnel")
    data.way([(45, 0), (45, 3)], tunnel="yes", highway="primary", ref="A 3")
    data.way(square(48, 0, 3), man_made="tunnel", name="Other Outline")
    data.way([(49, 1), (49, 1.3)], tunnel="yes", highway="service")
    data.node(50, 0, junction="yes", name="Four Lane Ends")
    # junctions that are only a relation of their roads, the second one is found as a street already
    roads = [data.way([(56, x), (56, x + 1)], highway="primary", ref="A 3") for x in range(2)]
    data.relation([("way", way, "") for way in roads], type="junction", name="Test Corner")
    data.way([(57, 0), (57, 1)], highway="primary", name="Test Roundabout", junction="roundabout")
    data.relation([("way", roads[0], "")], type="junction", name="Test Roundabout")
    data.node(52, 0, junction="yes")
    data.way(square(20.5, -10, 2), highway="services", name="Moto Test West Services")
    # on the other side of the motorway
    data.way(square(19, -10, 0.5), highway="services", name="Moto Test West Services")
    data.way(square(60, 0, 10), natural="water", water="lake", name="Llyn Prawf")
    data.way(square(75, 0, 4), natural="water", waterway="dock", name="Test Dock")
    data.way(square(80, 0, 1), natural="water", name="Duck Pond")
    outer = data.way(square(85, 0, 8))
    data.relation([("way", outer, "outer")], type="multipolygon", natural="water", name="Loch Test")
    data.way(square(95, 0, 4), natural="water", water="river", name="River Test")
    return data


class IndexTest(unittest.TestCase):
    """Builds the index from an extract that `extract` returns"""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        path = Path(cls.folder.name)
        cls.extract().write(path / "village.osm")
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

    def houses(self, street):
        """{number: (postcode, whether it is calculated, x)} of a street"""
        [(postcodes, packed, lat, lng)] = self.rows(
            "select postcodes, list, lat, lng from house join street on street = id where name = ?", street)  # fmt: skip
        houses = house_list.unpack(packed, (lat, lng), (postcodes or "").split("|"))
        self.assertEqual(len(houses), len({house[0] for house in houses}))
        return {n: (code, calculated, (p[1] / 1e6 - LNG) / STEP) for n, p, code, calculated in houses}


class Village(IndexTest):
    extract = staticmethod(village)

    def test_places(self):
        self.assertEqual(
            [("Testford", None, 5000), ("Hill", 1, None), ("Far Away", None, None), ("Far Corner", 3, None),
             ("Nowhere", None, None), ("Ring", None, None), ("Eye", None, None), ("Unfinished", None, None),
             ("Nowhere Island", None, None)],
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
        # both ways to write the name are the same street
        # the last one has no street in its address
        houses = [(number, code) for number, (code, _, _) in self.houses("St David's Road").items()]
        self.assertEqual([("7", "LD1 1AA"), ("9a", ""), ("11", "LD1 1AB")], houses)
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


class Addresses(IndexTest):
    extract = staticmethod(addresses)

    def places_of(self, street):
        """The places that streets with this name are in, and their house numbers"""
        return {place: [house[0] for house in house_list.unpack(packed, (0, 0), (codes or "").split("|"))]
                for place, codes, packed in self.rows(
                    "select place.name, postcodes, list from street join place on place.id = street.place "
                    "join house on house.street = street.id where street.name = ?", street)}  # fmt: skip

    def test_numbers(self):
        """What the number of a house stands for, so that none of it is calculated once more"""
        for text, numbers in (("12a", {12}), ("12-16", {12, 13, 14, 15, 16}), ("1,2;4-6", {1, 2, 4, 5, 6}),
                              ("51-53-55", {51, 52, 53, 54, 55}), ("10a & 11b", {10, 11}), ("3+5", {3, 5}),
                              ("12/3", {12}), ("16-12", {12, 16}), ("Unit 7", set()), ("", set())):  # fmt: skip
            self.assertEqual(numbers, index.numbers_of(text), text)

    def test_drawn_houses_win(self):
        """Also in the next district, and next to it with another street"""
        self.assertEqual({"West": ["2", "6", "8"], "East": ["4"]}, self.places_of("Twin Road"))
        self.assertEqual({"Testford": ["2", "4", "6", "11", "13", "14", "26"]}, self.places_of("Other Street"))
        self.assertEqual({"Testford": ["12"]}, self.places_of("Other Place"))

    def test_interpolation(self):
        houses = self.houses("Long Street")
        calculated = {number: house for number, house in houses.items() if house[1]}
        self.assertEqual({"3", "5", "6", "103", "106"}, set(calculated))
        self.assertAlmostEqual(1.4, houses["6"][2], 1)
        self.assertAlmostEqual(3.67, houses["106"][2], 1)
        self.assertEqual("LD1 1AA", houses["6"][0])  # both ends have it
        self.assertAlmostEqual(5, houses["4"][2], 1)  # its own point
        self.assertEqual({"4", "13"}, {number for number, house in self.houses("Other Street").items() if house[1]})

    def test_evidence_for_the_street(self):
        there = self.houses("Long Street")
        for number in ("70", "72", "74", "75", "80", "83", "90"):
            self.assertIn(number, there)
        self.assertEqual({"73"}, set(self.houses("Mews")))
        names = [name for (name,) in self.rows("select distinct name from street join house on street = id")]
        everywhere = [houses for name in names for houses in self.places_of(name).values()]
        self.assertFalse(any("92" in houses for houses in everywhere))
        self.assertEqual(1, sum("60" in houses for houses in everywhere))

    def test_places_without_streets(self):
        self.assertEqual({"5"}, set(self.houses("Llandest")))
        self.assertEqual([("Llandest",)], self.rows(
            "select place.name from street join place on place.id = street.place where street.name = 'Llandest'"))  # fmt: skip
        self.assertEqual({"Testford": ["301", "302"]}, self.places_of("Test Court"))
        self.assertIn("303", self.houses("Long Street"))
        self.assertTrue({"301", "302"}.isdisjoint(self.houses("Long Street")))
        self.assertEqual({"Testford": ["1"]}, self.places_of("The Square"))
        self.assertEqual({"Testford": ["1"]}, self.places_of("Freeport"))
        # it says which town, and no street is near
        self.assertEqual({"91"}, set(self.houses("Testford")))

    def test_known_places(self):
        """The check says exactly what is missing or somewhere else, and only stops if it is more than a few"""
        search = check_content.Search(self.result)
        self.addCleanup(search.db.close)
        far = LAT + 0.05  # 5.5 km
        known = {
            "addresses": [["60", "Long Street", "Testford", LAT, LNG, 500], ["99", "Long Street", "Testford", LAT, LNG, 500]],
            "postcodes": [["LD1 1AB", LAT, LNG, 500], ["LD1 1AB", far, LNG, 500]],
            "names": {"towns": [["Testford", LAT, LNG, 500, "place=town"], ["Test", LAT, LNG, 500]]},
            "texts": {"streets": [["street long", LAT, LNG, 1000], ["long street", LAT, LNG, 1000, "railway=station"]]},
            "positions": [["Testford", LAT, LNG], ["Llandest", LAT, LNG]],
        }  # fmt: skip
        self.assertEqual({
            "addresses": (["address 99 Long Street, Testford: nothing"], 2),
            "postcodes": (["postcode LD1 1AB: the nearest is 5.5 km away"], 2),
            "towns": (["towns: Test: nothing"], 2),
            # a street with the name of the station isn't the station
            "streets": (["streets: long street: nothing"], 2),
            "positions": ([f"position {LAT}, {LNG}, it is in Testford: nothing"], 2),
        }, check_content.missing_places(search, known))  # fmt: skip

        def check(**groups):
            """:param groups: how many entries they have, and how many of these are missing"""
            entries = {name: [["Testford", LAT, LNG, 500]] * (total - missing) + [["Test", LAT, LNG, 500]] * missing
                       for name, (total, missing) in groups.items()}  # fmt: skip
            checks, output = check_content.Checks(), io.StringIO()
            with redirect_stdout(output):
                check_content.check_known_places(checks, search, {"names": entries, "texts": {}, "positions": []})
            self.assertEqual(sum(missing for _, missing in groups.values()), output.getvalue().count(": Test: nothing"))
            return not checks.failed

        # a few of all, but not most of one kind
        self.assertTrue(check(towns=(20, 1), bridges=(6, 1), stations=(6, 1)))
        self.assertFalse(check(towns=(20, 1), bridges=(6, 1), stations=(6, 1), lakes=(6, 1)))
        self.assertTrue(check(towns=(90, 0), stations=(6, 2)))
        self.assertFalse(check(towns=(90, 0), stations=(6, 3)))
        self.assertTrue(check(towns=(90, 0), stations=(3, 1)))
        self.assertFalse(check(towns=(90, 0), stations=(3, 2)))


class Landmarks(IndexTest):
    extract = staticmethod(landmarks)

    def test_islands(self):
        self.assertEqual([("Gull Rock", "place=islet"), ("Known Island", "place=island"),
                          ("Large Island", "place=island"), ("Testford", "place=town")],
                         self.rows("select place.name, tag from place join kind on kind.id = kind order by place.name"))  # fmt: skip

    def test_bridges_and_others(self):
        self.assertEqual([
            ("Four Lane Ends", "junction=yes"), ("Llyn Prawf", "natural=water"), ("Loch Test", "natural=water"),
            ("Moto Test West Services", "highway=services"), ("Moto Test West Services", "highway=services"),
            ("Old Bridge", "man_made=bridge"), ("Outline Tunnel", "man_made=tunnel"), ("Road Tunnel", "man_made=tunnel"),
            ("Test Bridge", "man_made=bridge"), ("Test Corner", "junction=yes"), ("Test Viaduct", "man_made=bridge"),
        ], self.rows("select poi.name, tag from poi join kind on kind.id = kind order by poi.name, tag"))  # fmt: skip
        for text in ("test bridge", "pont y prawf", "traphont prawf", "llyn prawf", "test west", "m99 services"):
            self.assertTrue(self.find(text, 2), text)
        self.assertEqual([("Test West Services",)] * 2, self.rows("select name from name where name like 'Test West%'"))
        # a service area is no street
        self.assertEqual([("A 3",), ("M99",), ("Street Bridge",), ("Test Roundabout",)],
                         self.rows("select name from street order by name"))  # fmt: skip


if __name__ == "__main__":
    unittest.main()
