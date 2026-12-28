"""What the maps tell about cameras, level crossings, school zones and railways, with the real Tilemaker"""

import unittest

from test_tiles import Extract, Tiles

from waypack import alerts, vector_tile, week

# Whose streets are only so many degrees long: 0.001 are about 111 m to the north and 65 m to the east
LAT, LNG = 54.10, -4.60


class Places(unittest.TestCase):
    def points(self, extract, kind):
        """The attributes of the points of a type from the south to the north, in the order of the extract"""
        found = {}
        for tile, feature in Tiles("im", extract).features:
            if tile[0] == 14 and feature.tags["type"] == kind:
                [[(x, y)]] = vector_tile.lines(feature)
                tags = {key: value for key, value in feature.tags.items() if key not in ("type", "name")}
                found[-(tile[2] + y / feature.extent)] = tags
        return [tags for _, tags in sorted(found.items())]


class Cameras(Places):
    def cameras(self, *cameras):
        """
        :param cameras: (tags of the camera, [(tags of a relation, how far it goes to the north and to the east)])
        :return: the attributes of the cameras
        """
        extract = Extract(LAT, LNG)
        for tags, relations in cameras:
            camera = extract.node({"highway": "speed_camera"} | tags)
            for more, *ends in relations:
                # each pair is a place where a direction begins and one where it ends
                begins, others = [], []
                for up, right in ends:
                    begins.append(extract.node(up=-up / 2, right=-right / 2))
                    others.append(extract.node(up=up / 2 - 1e-5, right=right / 2))
                roles = {"device": [camera], "from": begins, "to": others}
                extract.relation([], nodes=roles, **{"type": "enforcement", "enforcement": "maxspeed"} | more)
        return self.points(extract, "tec_common")

    def test_limits(self):
        """In km/h. The one of the camera itself counts more than the one of its relation."""
        self.assertEqual(
            [{"maxspeed": 48}, {}, {"maxspeed": 64, "direction": 0}, {"maxspeed": 48, "direction": 0}, {},
             {"maxspeed": 97, "enforcement": "average_speed"}, {"maxspeed": 80, "direction": 0}, {"direction": 0}],
            self.cameras(
                ({"maxspeed": "30 mph"}, []),
                ({"maxspeed": "Variable"}, []),
                ({}, [({"maxspeed": "40 mph"}, (0.001, 0))]),
                ({"maxspeed": "30 mph"}, [({"maxspeed": "40 mph"}, (0.001, 0))]),
                # nobody knows which one is right
                ({}, [({"maxspeed": "30 mph"}, (0.001, 0)), ({"maxspeed": "40 mph"}, (-0.001, 0))]),
                ({}, [({"enforcement": "average_speed", "maxspeed": "60 mph"}, (0.001, 0))]),
                # one that can't be true, with a better one or without
                ({"maxspeed": "50"}, [({"maxspeed": "50 mph"}, (0.001, 0))]),
                ({}, [({"maxspeed": "96 mph"}, (0.001, 0))]),
            ),
        )

    def test_units(self):
        """Where the signs are in mph a number without a unit is mostly a forgotten "mph" """
        for text, in_mph, in_kmh in (("30 mph", 48, 48), ("30mph", 48, 48), ("50 km/h", 50, 50), ("30", None, 30),
                                     ("50", None, 50), ("64", 64, 64), ("80", 80, 80), ("96 mph", None, None),
                                     ("4 mph", None, None), ("90 mph", None, None), ("0", None, None), ("200", None, None),
                                     ("Variable", None, None), ("30;50", None, None), ("", None, None)):  # fmt: skip
            self.assertEqual((in_mph, in_kmh), (alerts.limit_of(text, "mph"), alerts.limit_of(text, "km/h")), text)
        self.assertEqual(48, alerts.limit_of("30", "mph", True))

    def test_directions(self):
        """The one in which the vehicles drive, only from a relation that says from where to where"""
        north, east = (0.001, 0), (0, 0.001)
        self.assertEqual(
            [{"direction": 0}, {"direction": 90}, {"direction": 270}, {"direction": 0}, *[{}] * 9],
            self.cameras(
                ({}, [({}, north)]),
                # where the camera looks, which can be the front or the back of the vehicles
                ({"direction": "270"}, [({}, east)]),
                ({}, [({}, (0, -0.001))]),
                ({}, [({}, north), ({}, (0.001, 0.0001))]),
                ({"direction": "90"}, []),
                # both directions, in one relation or in two
                ({}, [({}, north, (-0.001, 0))]),
                ({}, [({}, north), ({}, (-0.001, 0))]),
                # too close together, or so far away that the road can turn
                ({}, [({}, (0.00001, 0))]),
                ({}, [({}, (0.02, 0))]),
                ({}, [({"enforcement": "access"}, north)]),
                # the camera itself says that it is for both
                ({"direction": "both"}, [({}, north)]),
                ({"direction": "N;S"}, [({}, north)]),
                ({"direction": "10;190"}, [({}, north)]),
            ),
        )

    def test_directions_against_the_street(self):
        """All cameras measure to the north. The nearest streets say whether that can be true."""
        up, one_way = 0.002, {"highway": "primary", "oneway": "yes"}
        # (the streets as (tags, metres to the east of the camera, whether they lead to the south), whether it can be)
        cases = [
            ([(one_way, 5, False)], True), ([(one_way, 5, True)], False),
            ([({"highway": "primary", "oneway": "-1"}, 5, False)], False), ([({"highway": "motorway"}, 5, True)], False),
            ([({"highway": "motorway", "oneway": "no"}, 5, True)], True), ([({"highway": "primary"}, 5, True)], True),
            # between the two sides of a road. In the middle it can be for each of them.
            ([(one_way, 4, True), (one_way, -7, False)], False), ([(one_way, 4, False), (one_way, -7, True)], True),
            ([(one_way, 4, True), (one_way, -4.5, False)], True),
            # paths don't count, and streets that are far away neither
            ([({"highway": "cycleway", "oneway": "yes"}, 2, True), (one_way, 5, False)], True),
            ([(one_way, 400, True)], True),
        ]  # fmt: skip
        extract = Extract(LAT, LNG)
        for i, (streets, _) in enumerate(cases):
            north = 0.01 * i  # far enough away from the others
            camera = extract.node({"highway": "speed_camera"}, up=north)
            begin, end = (extract.node(up=north + side, right=1e-6) for side in (-0.0005, 0.0005))
            extract.relation([], nodes={"device": [camera], "from": [begin], "to": [end]}, type="enforcement",
                             enforcement="maxspeed")  # fmt: skip
            for tags, metres, leads_south in streets:
                ends = [extract.node(up=north + side, right=metres / 65_200) for side in (-up, up)]
                extract.way(reversed(ends) if leads_south else ends, tags)
        found = ["direction" in tags for tags in self.points(extract, "tec_common")]
        self.assertEqual([can_be for _, can_be in cases], found)

    def test_kinds(self):
        """Cameras for the average speed and for traffic lights aren't mixed with the others"""
        north = (0.001, 0)
        average, signals = {"enforcement": "average_speed"}, {"enforcement": "traffic_signals"}
        self.assertEqual(
            [average | {"maxspeed": 80}, average, average, signals, signals, {}, {"direction": 0}, {}],
            self.cameras(
                ({"enforcement": "average_speed", "maxspeed": "50 mph"}, []),
                ({"speed_camera": "SPECS"}, []),
                ({}, [({"enforcement": "average_speed"}, north)]),
                ({"description": "Red Light Camera"}, []),
                ({}, [({"enforcement": "traffic_signals"}, north)]),
                ({"description": "Speed and red light cameras"}, []),
                ({}, [({"enforcement": "traffic_signals;maxspeed"}, north)]),
                ({"enforcement": "maxspeed"}, []),
            ),
        )

    def test_kinds_in_a_text(self):
        """Mappers write it in many places"""
        average, signals = {"enforcement": "average_speed"}, {"enforcement": "traffic_signals"}
        texts = [
            ({"name": "Average speed camera (SPECS)"}, average), ({"note": "SPECS"}, average), ({"notes": "SPECS"}, average),
            ({"ref": "50mph Average Speed"}, average), ({"surveillance": "specs"}, average),
            ({"note": "Not currently operational", "type": "average_speed"}, average),
            ({"note": "Red Light Camera (Installed 2019)"}, signals), ({"name": "Red Light Camera"}, signals),
            ({"name": "Camera 40mph/ red light"}, {}), ({"note": "Red Light Camera with combined speed"}, {}),
            ({"note": "This is a fixed one and is not part of the average speed camera scheme"}, {}),
            ({"surveillance": "public", "ref": "17"}, {}),
        ]  # fmt: skip
        self.assertEqual([kind for _, kind in texts], self.cameras(*((tags, []) for tags, _ in texts)))

    def test_member_that_the_extract_lacks(self):
        extract = Extract(LAT, LNG)
        roles = {"device": [extract.node({"highway": "speed_camera"})], "from": [extract.node()], "to": [999]}
        extract.relation([], nodes=roles, type="enforcement", enforcement="maxspeed")
        self.assertEqual([{}], self.points(extract, "tec_common"))


class LevelCrossings(Places):
    # the tags besides railway=level_crossing, and what the map says about barriers
    BARRIERS = [
        ({}, None), ({"crossing:barrier": "no"}, "no"), ({"crossing:barrier": "half"}, "yes"),
        ({"crossing:barrier": "double_half"}, "yes"), ({"crossing:barrier": "full"}, "yes"),
        ({"crossing:barrier": "gates"}, "yes"), ({"crossing:barrier": "yes"}, "yes"),
        ({"crossing:barrier": "no", "barrier": "lift_gate"}, None), ({"barrier": "gate"}, "yes"),
        ({"crossing:barrier": "no", "barrier": "bollard"}, "no"), ({"crossing:barrier": "half", "barrier": "gate"}, "yes"),
        ({"barrier": "bollard"}, None), ({"level_crossing": "automatic_barrier"}, "yes"),
        ({"level_crossing": "uncontrolled"}, None), ({"crossing": "uncontrolled"}, None), ({"crossing:light": "yes"}, None),
    ]  # fmt: skip

    def test_barriers(self):
        extract = Extract(LAT, LNG)
        for tags, _ in self.BARRIERS:
            extract.node({"railway": "level_crossing"} | tags)
        expected = [{"barrier": barrier} if barrier else {} for _, barrier in self.BARRIERS]
        self.assertEqual(expected, self.points(extract, "poi_level_crossing"))

    def test_trams(self):
        """Their crossings aren't level crossings"""
        extract = Extract(LAT, LNG)
        for value in ("tram_level_crossing", "tram_crossing", "crossing"):
            extract.node({"railway": value, "crossing:barrier": "no"})
        self.assertEqual([], self.points(extract, "poi_level_crossing"))

    def test_streets_keep_their_point(self):
        """That's how Navit tells the street of a crossing from one on a bridge over it. All lines are straight here, so
        nothing else needs a point in the middle of them."""
        extract = Extract(LAT, LNG)
        crossing = extract.node({"railway": "level_crossing"})
        ends = [[extract.node(right=side), extract.node(right=-side)] for side in (0.002, 0.0015)]
        ends[0][1] = extract.node(up=-4e-5, right=-0.002)
        middle = LAT + 1e-5  # the latitude of the crossing
        north, south = (extract.node(up=middle - LAT - (crossing + i) / 1e5 + up) for i, up in ((5, 0.002), (6, -0.002)))
        extract.way([ends[0][0], crossing, ends[0][1]], {"highway": "residential", "name": "Crossing Road"})
        extract.way([north, crossing, south], {"railway": "rail"})
        bridge = [extract.node(up=middle - LAT - (crossing + i) / 1e5 + up, right=side)
                  for i, up, side in ((7, 0.001, 0.002), (8, -0.001, -0.002))]  # fmt: skip
        extract.way(bridge, {"highway": "primary", "name": "Bridge Road", "bridge": "yes", "layer": "1"})
        features = [feature for tile, feature in Tiles("im", extract).features if tile[0] == 14]
        [place] = [vector_tile.lines(feature)[0][0] for feature in features if feature.tags["type"] == "poi_level_crossing"]
        # both are rounded to the units of the tile, which are 0.35 m
        near = {feature.tags["name"] for feature in features if feature.layer == "street"
                for line in vector_tile.lines(feature) for point in line
                if max(abs(a - b) for a, b in zip(point, place)) <= 1}  # fmt: skip
        self.assertEqual({"Crossing Road"}, near)


class Schools(unittest.TestCase):
    TIMES = "20 mph @ (Mo-Fr 08:30-09:15, 15:00-16:00)"

    def zones(self, extract, *names):
        """What the map says about these streets"""
        found = Tiles("im", extract).by_name()
        return [(found[name].get("hazard"), found[name].get("hours")) for name in names]

    def test_zones(self):
        extract = Extract(LAT, LNG)
        extract.area(amenity="school")
        streets = [
            ({"maxspeed:conditional": self.TIMES}, True),
            ({"maxspeed:conditional": "20 mph @ flashing"}, None),
            ({"maxspeed:conditional": "20 mph @ (when lights flash)"}, None),
            ({"hazard": "school_zone"}, None),
            ({"hazard": "school_zone", "maxspeed:conditional": "20 mph @ flashing"}, None),
            ({"maxspeed:variable": "school_zone"}, None),
            # these are for something else
            ({"maxspeed:conditional": "20 mph @ (weight>20)"}, False),
            ({"maxspeed:conditional": "30 mph @ (2023 Jan 23 - 2028 Apr 31)"}, False),
            ({"maxspeed:conditional": "30 @ (22:00-06:00)"}, False),
            ({"maxspeed:conditional": "80 @ (Mo-Fr 08:00-09:00)"}, False),
            ({"maxspeed:variable": "peak_traffic"}, False),
            ({"hazard": "children"}, False),
            ({}, False),
            # not only from Monday to Friday, only in some years, and a limit that isn't lower than the usual one
            ({"maxspeed:conditional": "20 mph @ (07:00-19:00)"}, False),
            ({"maxspeed:conditional": "20 mph @ (Mo-Su 10:00-18:00)"}, False),
            ({"maxspeed:conditional": "20 mph @ (2026 Jan 05-2026 Feb 28 07:00-18:00)"}, False),
            ({"maxspeed:conditional": "20 mph @ (2026 Jan 05-2026 Feb 28 Mo-Fr 07:00-18:00)"}, False),
            ({"maxspeed": "20 mph", "maxspeed:conditional": "30 mph @ (Mo-Fr 09:30-15:00)"}, False),
            # if it also counts at other times, or nobody knows when, the times alone would be wrong
            ({"maxspeed:conditional": self.TIMES + "; 20 mph @ flashing"}, None),
            ({"maxspeed:conditional": self.TIMES + "; 20 mph @ (Mo-Fr 12:00-13:00)"}, None),
            ({"maxspeed:conditional": self.TIMES + "; 20 mph @ (Mo-Fr whenever)"}, None),
            ({"maxspeed": "30 mph", "maxspeed:conditional": self.TIMES + "; 60 mph @ (22:00-06:00)"}, True),
        ]
        for i, (tags, _) in enumerate(streets):
            extract.way([extract.node(), extract.node(right=0.002)], {"highway": "residential", "name": f"S{i}"} | tags)
        found = self.zones(extract, *(f"S{i}" for i in range(len(streets))))
        self.assertEqual([None if kind is False else "school_zone" for _, kind in streets], [hazard for hazard, _ in found])
        self.assertEqual([kind is True for _, kind in streets], [hours is not None for _, hours in found])
        monday = [(510, 555), (900, 960)]
        [(_, _, times)] = week.read(found[0][1])
        self.assertEqual([(day * 1440 + begin, day * 1440 + end) for day in range(5) for begin, end in monday], times)

    def test_times_and_lights(self):
        """The first text is the one of the Isle of Man. The lights are never on at other times."""
        texts = ["20 mph @ ((Mo-Fr 08:20-09:15, 15:10-16:30; SH off) AND signal)",
                 "20 mph @ (Mo-Fr 08:20-09:15 AND flashing)", "20 mph @ (SH off AND flashing)"]  # fmt: skip
        extract = Extract(LAT, LNG)
        extract.area(amenity="school")
        for i, text in enumerate(texts):
            tags = {"highway": "residential", "name": f"S{i}", "maxspeed": "30 mph", "maxspeed:conditional": text}
            extract.way([extract.node(), extract.node(right=0.002)], tags)
        found = self.zones(extract, *(f"S{i}" for i in range(len(texts))))
        self.assertEqual(["school_zone"] * 3, [hazard for hazard, _ in found])
        first = "500-555,910-990,1940-1995,2350-2430,3380-3435,3790-3870,4820-4875,5230-5310,6260-6315,6670-6750!"
        self.assertEqual([first, "500-555,1940-1995,3380-3435,4820-4875,6260-6315", None], [hours for _, hours in found])

    def test_street_that_goes_on(self):
        """With the same times it is a part of the zone, also if the school is farther away"""
        extract = Extract(LAT, LNG)
        extract.area(amenity="school")
        # they begin and end so many metres to the east of the school
        nodes = [extract.node(right=(13 + metres) / 65_200) for metres in (20, 200, 400, 600, 800)]
        other = self.TIMES.replace("08:30", "08:00")
        for i, text in enumerate((self.TIMES, self.TIMES, self.TIMES, other)):
            extract.way(nodes[i : i + 2], {"highway": "tertiary", "name": f"S{i}", "maxspeed:conditional": text})
        extract.way([extract.node(right=0.02), extract.node(right=0.03)],
                    {"highway": "tertiary", "name": "S4", "maxspeed:conditional": self.TIMES})  # fmt: skip
        found = [None not in zone for zone in self.zones(extract, *(f"S{i}" for i in range(5)))]
        self.assertEqual([True, True, True, False, False], found)

    def test_far_from_a_school(self):
        """Lights can be some way before it, but a limit with times is only for a school right beside it"""
        extract = Extract(LAT, LNG)
        extract.area(amenity="school")
        streets = [({"maxspeed:conditional": self.TIMES}, 80, True), ({"maxspeed:conditional": self.TIMES}, 130, False),
                   ({"maxspeed:conditional": "20 mph @ flashing"}, 450, True),
                   ({"maxspeed:conditional": "20 mph @ flashing"}, 550, False), ({"hazard": "school_zone"}, 550, True)]  # fmt: skip
        for i, (tags, far, _) in enumerate(streets):
            # to the east of the school, which goes 13 m there. A degree has 65,200 m.
            ends = (extract.node(right=(13 + metres) / 65_200) for metres in (far, far + 100))
            extract.way(ends, {"highway": "residential", "name": f"S{i}"} | tags)
        found = self.zones(extract, *(f"S{i}" for i in range(len(streets))))
        self.assertEqual([is_zone for *_, is_zone in streets], [hazard == "school_zone" for hazard, _ in found])

    def test_schools_of_all_forms(self):
        """As a point, an area, and a relation with several ones"""
        for form in ("point", "area", "relation", "none"):
            extract = Extract(LAT, LNG)
            if form == "point":
                extract.node({"amenity": "school"})
            elif form == "area":
                extract.area(amenity="school")
            elif form == "relation":
                extract.relation([extract.area(), extract.area()], type="multipolygon", amenity="school")
            extract.way([extract.node(), extract.node(right=0.002)],
                        {"highway": "tertiary", "name": "Street", "maxspeed:conditional": "20 mph @ flashing"})  # fmt: skip
            self.assertEqual([(None if form == "none" else "school_zone", None)], self.zones(extract, "Street"), form)


class Conditions(unittest.TestCase):
    def test_conditions(self):
        found = {
            "20 mph @ flashing": [(32, "flashing")],
            "20 @ lit signs": [(20, "lit signs")],
            "30 @ (Mo-Fr 07:00-17:00; SH off); 50 @ (22:00-06:00)": [(30, "Mo-Fr 07:00-17:00; SH off"), (50, "22:00-06:00")],
            "none @ (22:00-06:00)": [],
            "20 mph": [],
            "@": [],
            "": [],
        }
        for text, expected in found.items():
            self.assertEqual(expected, list(alerts.conditions(text, "mph" if "mph" in text else "km/h")), text)
        self.assertEqual([(32, "lit signs")], list(alerts.conditions("20 @ lit signs", "mph")))

    def test_times_of_schools(self):
        for value, expected in {"510-555,900-960": True, "510-555!": True, "0601-0831:510-555": True, "0-10080": False,
                                "1320-1800": False, "360-1140": True, "360-1141": False, "0101-1231:": False,
                                "6270-6900": True, "510-555,7710-7755": False}.items():  # fmt: skip
            self.assertEqual(expected, alerts.is_for_school(value), value)


class Railways(unittest.TestCase):
    def test_service(self):
        extract = Extract(LAT, LNG)
        for service in ("yard", "siding", "spur", None):
            extract.line(railway="rail", **{"service": service} if service else {})
        extract.line(highway="service", service="yard", name="Street")
        tiles = Tiles("im", extract)
        self.assertCountEqual([{"type": "rail"}, {"type": "rail", "service": "siding"}, {"type": "rail", "service": "yard"}],
                              tiles.tags("rail"))  # fmt: skip
        self.assertEqual([{"type": "rail"}], tiles.tags("rail", 12))
        self.assertNotIn("service", tiles.by_name()["Street"])

    def light_rails(self, places):
        """Two tracks that are connected and one that isn't, with these places of a tram at the first one"""
        extract = Extract(LAT, LNG)
        nodes = [extract.node({"railway": place}, right=0.001 * i) for i, place in enumerate(places)]
        end = extract.node(right=0.01)
        extract.way([*nodes, end], {"railway": "light_rail", "bridge": "yes"})
        extract.way([end, extract.node(right=0.02)], {"railway": "light_rail"})
        extract.line(railway="light_rail", layer="1")
        return Tiles("im", extract).tags("rail_light")

    def test_trams(self):
        """A light rail is one if the network has the crossings or stops of a tram, wherever they are"""
        bridge, plain, other = ({"type": "rail_light"} | more for more in ({"bridge": True}, {}, {"layer": 1}))
        tram = {"tram": True}
        found = self.light_rails(["tram_stop", "tram_crossing", "tram_level_crossing"])
        self.assertCountEqual([bridge | tram, plain | tram, other], found)
        # two can be a mistake, and level crossings are no sign of a tram
        found = self.light_rails(["tram_stop", "tram_crossing", "level_crossing", "level_crossing"])
        self.assertCountEqual([bridge, plain, other], found)
        # a railway that is a tram only in a town
        found = self.light_rails(["tram_crossing"] * 3 + ["level_crossing"] * 3)
        self.assertCountEqual([bridge, plain, other], found)
        found = self.light_rails(["tram_crossing"] * 3 + ["level_crossing"] * 2)
        self.assertCountEqual([bridge | tram, plain | tram, other], found)


if __name__ == "__main__":
    unittest.main()
