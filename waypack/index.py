"""Makes the search index of a region, chapter 5 of the format.

    python3 -m waypack.index <region id> <build> <objects.pickle> <search.sqlite>

Reads what extract.py has collected and decides what becomes a row, what its kind is, which town and which street it
belongs to, and with which words it can be found.
"""

import pickle
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy
import shapely

from waypack import hours, house_list, interpolation, kinds, normaliser, plugs, regions
from waypack.landmarks import Landmarks
from waypack.normaliser import normalised
from waypack.projection import metres, project, project_line, scale
from waypack.shapes import Relations, inner_point, main_part, mercator_area, nearest_to_middle

OSM = {"n": 0, "w": 1, "r": 2}

OUTSIDE = 100  # metres. The outlines of two regions don't fit exactly, so both have what is on the border
# A county at the border of the region lacks the lines that are on the other side. Its neighbour lacks most of them.
COUNTY_GAP, COUNTY_MISSING = 5000, 0.25
SAME_PLACE = 5000  # metres between the area and the node of a place, if they have the same name
SAME_POI = 500  # the same for a relation of a point of interest
FAR_TOWN = 30000  # a town that an address names isn't farther away, and no street is listed for one that is
FAR_STREET = 3000  # the same for a street
NEAR_HOUSE = 20  # from a point of interest to a house number that tells its street
NEAR_STREET = 100  # to the nearest street if there is none
# From a house number without a street to the street that it most likely belongs to. These were tried in Wales and
# Scotland with numbers whose street is known, see README.md.
NEAR_NUMBER = 50  # to the nearest street. Between 50 and 100 m only half of them were right, so there is no answer.
NEAR_NEIGHBOUR = 20  # to a house with a street
SAME_POSTCODE = 500  # a postcode has about 15 houses. One that is farther away has a wrong code.
POSTCODE_SHARE = 0.8  # of the houses with this postcode that are in the same street
VOTES, VOTES_SHARE, NEAR_VOTED = 3, 0.7, 100  # the street that is the nearest one for most houses of the postcode

# A calculated number is wrong if somebody has drawn the house. It can be in the next district, where the same street is
# another row of the index, or its address has another form of the name of the street.
SAME_STREET = 1000  # to a house with this number in a street with the same name
SAME_NUMBER = 20  # to one in any other street

# How large the surroundings of a place are, in metres. The nearest place is the one with the smallest part of it.
PLACE_SIZE = {"city": 9000, "town": 4000, "borough": 4000, "suburb": 2000, "village": 1500, "quarter": 1200,
              "neighbourhood": 900, "hamlet": 700}  # fmt: skip
OWN_PLACE = 3000  # The place of an address isn't farther away, or not more than its size. Many places have the same name.
PLACE_RANK = {"city": 8, "town": 6, "borough": 6, "village": 4, "suburb": 4, "quarter": 3, "hamlet": 2,
              "neighbourhood": 2}  # fmt: skip
TOWNS = {"city", "town", "borough"}
DISTRICTS = {"suburb", "quarter", "neighbourhood"}
# How far away the town of a district can be, as a part of the size of the town: 22 km for a city, 10 km for a town
TOWN_REACH = 2.5
# In the country a district is a part of a village instead. A town within its own size is always better.
VILLAGE_DISADVANTAGE = 1

STREET_RANK = {"motorway": 9, "trunk": 8, "primary": 7, "secondary": 6, "tertiary": 5, "residential": 4,
               "unclassified": 4, "living_street": 4}  # fmt: skip
NUMBERED = {"motorway", "trunk", "primary", "secondary", "tertiary"}
# nothing has its address there
NO_ADDRESS = {"motorway", "motorway_link", "trunk_link", "path", "cycleway", "bridleway", "track", "steps", "footway",
              "raceway", "construction", "proposed", "bus_stop", "platform", "corridor", "busway"}  # fmt: skip
# These roads aren't there, or not yet. The map and the routes don't have them.
NO_ROAD = {"proposed", "planned", "abandoned", "disused", "razed", "no",
           "services", "rest_area"}  # areas, see landmarks.py  # fmt: skip
# The entrance is more often on the larger road than in the lane behind the house: metres that the others seem farther
MINOR = {"service": 20, "pedestrian": 5, "residential": 10, "unclassified": 10, "living_street": 10}

# These details are only taken for some kinds. The others have them as well, but nobody would look for them.
SOME_DETAILS = {
    "access": {"amenity=parking", "amenity=toilets", "amenity=charging_station"},
    "charge": {"amenity=parking", "amenity=charging_station"},
    "maxstay": {"amenity=parking", "amenity=charging_station"},
    # "no" is a charger for bicycles
    "motorcar": {"amenity=charging_station"},
    "network": {"amenity=charging_station"},
    "payment:contactless": {"amenity=charging_station"},
}
# Many more are in use, but only by one or two mappers each
FUELS = {"diesel", "HGV_diesel", "GTL_diesel", "octane_91", "octane_95", "octane_97", "octane_98", "octane_99",
         "octane_100", "e5", "e10", "e85", "biodiesel", "lpg", "cng", "lng", "h35", "h70", "adblue"}  # fmt: skip

OTHER_NAMES = {"alt_name", "old_name", "short_name", "loc_name", "official_name", "int_name"}
NUMBER_AS_NAME = re.compile(r"[A-Z]{1,3} \d{1,4}")


NUMBERS = re.compile(r"\s*\d+[a-zA-Z]?(?:\s*[-\u2013]\s*\d+[a-zA-Z]?)*", re.ASCII)


def numbers_of(text):
    """
    All numbers that a house number stands for: 12a is 12, 12-16 is everything from 12 to 16, and 1,3;5-7 is a list.
    12/3 is only 12, because the 3 is a flat.
    """
    ret = set()
    for part in re.split(r"[,;&+]", text):
        match = NUMBERS.match(part)
        numbers = [int(number) for number in re.findall(r"\d+", match[0], re.ASCII)] if match else []
        ret.update(numbers)
        for first, last in zip(numbers, numbers[1:]):
            if first < last <= first + 100:
                ret.update(range(first, last))
    return ret


def poi_cell(position):
    return (position[0] + 90_000_000) // 62_500 * 5760 + (position[1] + 180_000_000) // 62_500


def house_cell(position):
    return (position[0] + 90_000_000) // 5_000 * 72_000 + (position[1] + 180_000_000) // 5_000


def small_cell(position):
    """At least 20 m high and wide up to 72 degrees north, see SAME_NUMBER"""
    return position[0] // 200, position[1] // 600


def surroundings_word(position):
    """Each row has a word for its cell of 0.25 degrees, so that the ones around the vehicle can be asked for"""
    return f"\ue000{(position[0] + 90_000_000) // 250_000 * 1440 + (position[1] + 180_000_000) // 250_000}"


def town_word(place):
    return f"\ue001{place}"


def within(a, b, limit):
    return abs(a[0] - b[0]) * 0.1112 < limit and metres(a, b) < limit


def separate(names):
    """OpenStreetMap has several names in one tag with ; between them, and so has the table `name` of the index"""
    return [name.strip() for name in names.split(";") if name.strip()]


def add_names(names, others):
    """
    The names that somebody has given to the same thing at another place. None of them gets lost, so "Aird" and "Àird"
    are both found then.
    """
    for key, value in others.items():
        if key == "name" and names.get(key, value) != value:
            key = "alt_name"
        if key not in names:
            names[key] = value
        elif names[key] != value:
            known = separate(names[key])
            names[key] = ";".join(known + [name for name in dict.fromkeys(separate(value)) if name not in known])


def points_of(positions):
    return shapely.points(numpy.array([project(p) for p in positions]).reshape(-1, 2))


def scales_of(positions):
    return numpy.cos(numpy.radians(numpy.array([p[0] for p in positions]) / 1e6))


class Region:
    """The outline, to keep what belongs to the package"""

    def __init__(self, outline):
        area = mercator_area(outline)
        shapely.prepare(area)
        self.area = area
        self._border = shapely.boundary(area)
        shapely.prepare(self._border)

    def contains(self, positions):
        """For each position whether it is inside, or only a bit outside"""
        if not len(positions):
            return numpy.zeros(0, bool)
        points = points_of(positions)
        ret = shapely.intersects(self.area, points)
        outside = numpy.flatnonzero(~ret)
        if len(outside):
            scales = scales_of([positions[i] for i in outside])
            ret[outside] = shapely.distance(self._border, points[outside]) * scales <= OUTSIDE
        return ret

    def distance_to_border(self, position):
        return shapely.distance(self._border, points_of([position])[0]) * scale(position)


class Areas:
    """Country, state, counties and municipalities"""

    def __init__(self, relations, shapes, region, outline):
        self.rows = []
        country = None
        for osm, relation in sorted(relations.items()):
            admin = relation.get("admin")
            if not admin or not 2 <= admin["level"] <= 10:
                continue
            name = relation["names"].get("name") or relation["names"].get("name:en")
            is_country = admin["level"] == 2 and admin["country"] in region.countries
            area = shapes.area(relation, COUNTY_GAP, COUNTY_MISSING)
            if area is None and osm == region.outline_relation:
                # an extract can lack a part of the border of its own region
                area = outline.area
            if not name or area is None and not is_country:
                continue
            row = dict(name=name, names=relation["names"], level=admin["level"], area=area, parent=None, osm=osm,
                       country=admin["country"] if admin["level"] == 2 else None)  # fmt: skip
            if is_country:
                country = row
            self.rows.append(row)
        if country is None:
            # the extract of a small region may lack the relation of its country
            code = region.countries[0]
            name = region.country_names[code]
            country = dict(name=name, names={"name": name}, level=2, area=None, parent=None, osm=0, country=code)
            self.rows.append(country)
        size = lambda row: 0 if row["area"] is None else shapely.area(row["area"])  # noqa: E731
        self.rows.sort(key=lambda row: (row["level"], -size(row), row["name"], row["osm"]))
        # with one country everything is in it, also where its outline is cut off
        self._country = country if len(region.countries) == 1 else None
        self._tree = shapely.STRtree([row["area"] for row in self.rows if row["area"] is not None])
        self._in_tree = [row for row in self.rows if row["area"] is not None]
        for row in self.rows:
            if row["area"] is not None:
                row["parent"] = self.at(inner_point(main_part(row["area"])), below=row["level"])

    def at(self, position, below=99):
        """The smallest area with this position"""
        found = self._tree.query(points_of([position])[0], predicate="intersects")
        found = [i for i in found if self._in_tree[i]["level"] < below]
        if found:
            return self._in_tree[max(found)]
        return self._country if below > 2 else None

    @staticmethod
    def with_parents(row):
        while row:
            yield row
            row = row["parent"]


class Places:
    """Towns, villages, districts, farms and everything else with a name. The most important one has the id 1."""

    def __init__(self, found, region, outline, areas):
        nodes = defaultdict(list)
        for place in found:
            if place["kind"] == "n" and place["names"].get("name"):
                nodes[place["names"]["name"]].append(place)
        rows = []
        for place in found:
            names = place["names"]
            name = next((names[key] for key in ["name", *region.shown_names] if names.get(key)), None)
            if not name or not place["position"]:
                continue
            # the area of a place that has a node as well
            if place["kind"] != "n" and nodes[name]:
                node = min(nodes[name], key=lambda node: (metres(place["position"], node["position"]), node["osm"]))
                if within(place["position"], node["position"], SAME_PLACE):
                    add_names(node["names"], names)
                    continue
            rows.append(dict(place, name=name))
        inside = outline.contains([row["position"] for row in rows])
        rows = [row for row, is_inside in zip(rows, inside) if is_inside]
        rows.sort(
            key=lambda r: (-PLACE_RANK.get(r["place"], 0), -r["population"], r["kind"] != "n", r["kind"], r["osm"])
        )
        self.rows = rows
        for i, row in enumerate(rows):
            row["id"] = i + 1
        self._prepare_nearest()
        for row in rows:
            row["town"] = None
            row["area"] = areas.at(row["position"])
        self._find_towns(outline)
        self._by_name = defaultdict(list)
        for row in rows:
            for key in ["name", "alt_name", *region.shown_names]:
                for name in dict.fromkeys(map(normalised, separate(row["names"].get(key, "")))):
                    self._by_name[name].append(row)
        self._shown_names = ["name", *region.shown_names]

    def _find_towns(self, outline):
        """The town or village that each district belongs to, or None if nobody can say"""
        towns = [row for row in self.rows if row["place"] in TOWNS or row["place"] == "village"]
        districts = [row for row in self.rows if row["place"] in DISTRICTS]
        if not towns or not districts:
            return
        positions = [row["position"] for row in districts]
        reach = TOWN_REACH * max(PLACE_SIZE[kind] for kind in TOWNS)
        found = shapely.STRtree(points_of([town["position"] for town in towns])).query(
            points_of(positions), "dwithin", reach / scales_of(positions) * 1.01
        )
        best = {}
        for i, j in zip(*found.tolist()):
            town = towns[j]
            parts = metres(positions[i], town["position"]) / PLACE_SIZE[town["place"]]
            if town["place"] == "village":
                parts += VILLAGE_DISADVANTAGE
            best[i] = min(best.get(i, (TOWN_REACH, 0)), (parts, town["id"]))
        for i, (parts, town) in best.items():
            # A city could be right behind the border of the region. If it were nearer than the best town here, only a
            # district close to its town is sure.
            behind = outline.distance_to_border(positions[i]) / PLACE_SIZE["city"]
            if town and parts <= max(behind, 0.75):
                districts[i]["town"] = town

    # The nearest place is asked for each street. So the places are in squares of the projection, and the ones of nine
    # squares are kept together.
    _SQUARE = 40_000

    def _prepare_nearest(self):
        self._squares, self._around = defaultdict(list), {}
        for row in self.rows:
            if row["place"] in PLACE_SIZE:
                x, y = project(row["position"])
                square = int(x // self._SQUARE), int(y // self._SQUARE)
                self._squares[square].append((x, y, PLACE_SIZE[row["place"]], row["id"]))

    def nearest(self, position):
        """The id of the place that a position belongs to"""
        x, y = project(position)
        column, line = int(x // self._SQUARE), int(y // self._SQUARE)
        for reach in (1, 3, 9):
            key = column, line, reach
            if key not in self._around:
                squares = [
                    self._squares.get((a, b), ())
                    for a in range(column - reach, column + reach + 1)
                    for b in range(line - reach, line + reach + 1)
                ]
                self._around[key] = numpy.array([place for square in squares for place in square]).reshape(-1, 4)
            around = self._around[key]
            if not len(around):
                continue
            distance = numpy.hypot(around[:, 0] - x, around[:, 1] - y)
            # so that the result doesn't depend on where the squares are
            near = distance <= reach * self._SQUARE
            if near.any():
                around, distance = around[near], distance[near]
                parts = distance / around[:, 2]
                return int(around[parts == parts.min(), 3].min())
        return 1 if self.rows else None

    def named(self, name, position):
        """The place that an address means, or None"""
        best = min(
            (
                (-PLACE_RANK.get(row["place"], 0), metres(row["position"], position), row["id"])
                for row in self._by_name.get(normalised(name), ())
                if metres(row["position"], position) < FAR_TOWN
            ),
            default=None,
        )
        return best[2] if best else None

    def of_address(self, name, position):
        """
        The place that addr:place of a house means, or None. An estate or a farm isn't one, because nobody would know
        where it is: such a house belongs to the village or town around it.
        """
        around = self.nearest(position)
        around = {around, self.rows[around - 1]["town"]} if around else ()
        best = min(
            (
                (metres(row["position"], position), row["id"])
                for row in self._by_name.get(normalised(name), ())
                if row["place"] in PLACE_SIZE
                and (
                    row["id"] in around
                    or metres(row["position"], position) < max(OWN_PLACE, PLACE_SIZE[row["place"]])
                )
            ),
            default=None,
        )
        return best[1] if best else None

    def town_ids(self, place, city, position):
        """The towns whose names are words of a street or of a point of interest"""
        ids = {place, self.rows[place - 1]["town"], self.named(city, position) if city else None} if place else set()
        return sorted(ids - {None})

    def names(self, ids):
        """The names of places in the languages of the region"""
        return [row["names"][key] for row in (self.rows[i - 1] for i in ids) for key in row["names"]
                if key in self._shown_names]  # fmt: skip


class Streets:
    """All ways with the same name in the same place are one street"""

    def __init__(self, ways, houses, calculated, places, outline):
        """
        :param houses: from extract.py
        :param calculated: from interpolation.py
        """
        self.rows, self._by_name = {}, defaultdict(list)
        self.guesses = Counter()  # what happened to the house numbers without a street in their address
        self.calculated = 0
        self._places = places
        self._main_roads = [], []  # the points of motorways and trunk roads, and the number of the road for each
        self._lines = []  # for the nearest street: (street, whether it only has a number, class, line)
        ways = [way for way in ways if way[3] not in NO_ROAD]
        inside = self._parts_inside(ways, outline)
        for (way, names, ref, highway, line, postcode), positions in zip(ways, inside):
            if not positions:
                continue
            refs = [part.strip() for part in (ref or "").split(";") if part.strip()]
            name, only_number = names.get("name"), False
            if not name:
                # a larger road that has only a number: the number is its name
                if highway not in NUMBERED or not refs:
                    continue
                name, only_number = refs[0], True
            position = positions[len(positions) // 2]
            row = self._row(name, places.nearest(position))
            row["points"].append(position)
            add_names(row["names"], names)
            row["rank"] = max(row["rank"], STREET_RANK.get(highway, 2) - only_number * 0.5)
            row["ways"].append(way)
            if highway in NUMBERED:
                row["refs"].update(refs)
            if highway in ("motorway", "trunk"):
                self._main_roads[0].extend(positions)
                self._main_roads[1].extend([refs] * len(positions))
            if highway not in NO_ADDRESS and len(line) >= 4:
                self._lines.append((row, only_number, highway, project_line(line)))
        for row in self.rows.values():
            self._by_name[normalised(row["name"])].append(row)
        self._points = {}
        self._add_houses(houses)
        self._add_calculated(calculated, houses)
        self._finish()

    @staticmethod
    def _parts_inside(ways, outline):
        """For each way its points that are in the region"""
        for start in range(0, len(ways), 20_000):
            part = ways[start : start + 20_000]
            points = [list(zip(way[4][::2], way[4][1::2])) for way in part]
            inside = outline.contains([p for line in points for p in line])
            offset = 0
            for line in points:
                own = inside[offset : offset + len(line)]
                offset += len(line)
                yield line if own.all() else [p for p, is_inside in zip(line, own) if is_inside]

    def _row(self, name, place):
        return self.rows.setdefault((name, place), dict(
            name=name, place=place, names={}, points=[], rank=1, ways=[], refs=Counter(), houses=[], cities=set(),
            postcodes=Counter(), calculated=set()))  # fmt: skip

    def named(self, name, position):
        """The row with this name that is the nearest one, or None"""
        name = normalised(name)
        rows = self._by_name.get(name)
        if not rows:
            return None
        if name not in self._points:
            points = [(*point, i) for i, row in enumerate(rows) for point in row["points"]]
            self._points[name] = numpy.array(points, dtype=float)
        points = self._points[name]
        dy, dx = points[:, 0] - position[0], (points[:, 1] - position[1]) * scale(position)
        distance = numpy.hypot(dy, dx)
        best = distance.argmin()  # the first one if there are several
        return rows[int(points[best, 2])] if distance[best] * 0.1112 < FAR_STREET else None

    def _add_houses(self, houses):
        self.house_points = []  # (position, street, osm)
        rest, in_towns = [], []
        for kind, osm, number, street, place, city, postcode, position, beside in houses:
            if not number:
                continue
            house = number.strip(), position, (postcode or "").strip().upper()
            name, own = street or place, None
            row = self.named(name, position) if name else None
            if not street and row is None:
                # A village without streets has numbers of its own. In a town only the street is missing.
                own = self._places.of_address(place, position) if place else None
                if not place or own and self._places.rows[own - 1]["place"] in TOWNS:
                    if not beside:
                        rest.append(house)
                        in_towns.append((place, own) if place else None)
                        continue
                    name, own, row = beside, None, self.named(beside, position)
            if row is None:
                # a street that the map only knows from its addresses, or a village without streets
                row = self._row(name, own or self._places.nearest(position))
                row["points"].append(position)
            row["houses"].append(house)
            self.house_points.append((position, row, osm * 4 + OSM[kind]))
            if city:
                row["cities"].add(city.strip())
            if house[2]:
                row["postcodes"][house[2]] += 1
        # only now, so that the result doesn't depend on the order of the houses
        for row in self.rows.values():
            if not row["ways"]:
                name = normalised(row["name"])
                self._by_name[name].append(row)
                self._points.pop(name, None)
        self._add_houses_without_street(rest, in_towns)

    def _add_houses_without_street(self, houses, towns):
        """
        They get the street that they most likely belong to. That is a guess, so it only adds the number to the street,
        but no town, and the streets of points of interest aren't guessed from it.

        :param towns: for each of them the town that its address names, as (name, id), or None
        """
        known = {(id(row), house[0]) for row in self.rows.values() for house in row["houses"]}
        for house, town, (row, how) in zip(houses, towns, self._likely_streets(houses)):
            if row is None and town:
                row, how = self._row(*town), "only the town"
                row["points"].append(house[1])
            if row is None:
                self.guesses["none"] += 1
            elif (id(row), house[0]) in known:
                # The same house is there twice, or this one belongs to another street. It doesn't get the next best one,
                # because that was right for only 32 of 100 numbers whose street is known.
                self.guesses["are there already"] += 1
            else:
                row["houses"].append(house)
                self.guesses[how] += 1

    def _likely_streets(self, houses):
        """For each house (row, how it was found) or (None, None). The best evidence is first."""
        ret = [(None, None)] * len(houses)
        if not houses:
            return ret
        by_code = defaultdict(list)  # the houses with a street: (position, row)
        codes = {house[2] for house in houses} - {""}
        for row in self.rows.values():
            for _, position, code in row["houses"]:
                if code in codes:
                    by_code[code].append((position, row))
        for i, (_, position, code) in enumerate(houses):
            near = [(metres(position, other), row["name"], row) for other, row in by_code[code]] if code else []
            near = [entry for entry in near if entry[0] < SAME_POSTCODE]
            if near:
                name, count = min(Counter(name for _, name, _ in near).items(), key=lambda p: (-p[1], p[0]))
                if count >= POSTCODE_SHARE * len(near):
                    row = min((entry for entry in near if entry[1] == name), key=lambda e: (e[0], e[2]["place"]))[2]
                    ret[i] = row, "by postcode"

        rest = [i for i in range(len(houses)) if ret[i][0] is None]
        neighbours = self._neighbours([houses[i][1] for i in rest], NEAR_NEIGHBOUR)
        for i, row in zip(rest, neighbours):
            if row:
                ret[i] = row, "of the next house"

        rest = [i for i in range(len(houses)) if ret[i][0] is None]
        nearest = dict(zip(rest, self._nearest_ways([houses[i][1] for i in rest], NEAR_NUMBER, named=True)))
        # all houses of the postcode say which street is the nearest one for them, also the ones that have a street
        voters = defaultdict(list)
        codes = {houses[i][2] for i in rest} - {""}
        for i, house in enumerate(houses):
            if house[2] in codes:
                voters[house[2]].append(house[1])
        for code in codes:
            voters[code] += [position for position, _ in by_code[code]]
        codes = sorted(code for code in codes if len(voters[code]) >= VOTES)
        votes = self._nearest_ways([p for code in codes for p in voters[code]], NEAR_NUMBER, named=True)
        votes = iter(votes)
        votes = {code: [(position, row) for position, row in zip(voters[code], votes) if row] for code in codes}
        voted = {}
        for i in rest:
            _, position, code = houses[i]
            near = Counter(row["name"] for other, row in votes.get(code, ()) if metres(position, other) < SAME_POSTCODE)
            if near.total() >= VOTES:
                name, count = min(near.items(), key=lambda p: (-p[1], p[0]))
                if count >= VOTES_SHARE * near.total():
                    voted[i] = name
        asked = sorted(voted)
        found = self._ways_near([houses[i][1] for i in asked], NEAR_VOTED, named=True)
        for i, rows in zip(asked, found):
            row = next((row for _, row in rows if row["name"] == voted[i]), None)
            if row:
                ret[i] = row, "most of its postcode"
        for i in rest:
            if ret[i][0] is None and nearest[i]:
                ret[i] = nearest[i], "nearest"
        return ret

    def _add_calculated(self, calculated, houses):
        """The numbers between two known ones, but only where nobody has drawn the house itself"""
        near = defaultdict(list)  # the measured houses around them
        cells = {(y + i, x + j) for _, position, _, _ in calculated for y, x in [small_cell(position)]
                 for i in (-1, 0, 1) for j in (-1, 0, 1)}  # fmt: skip
        for house in houses:
            if house[2] and small_cell(house[7]) in cells:
                near[small_cell(house[7])].append(house)
        in_street = {}  # {name of a street: {number: positions}}, for all rows with the name
        for text, position, postcode, name in calculated:
            row, number = self.named(name, position), int(text)
            if row is None:
                continue
            name = normalised(name)
            if name not in in_street:
                in_street[name] = defaultdict(list)
                for other in self._by_name[name]:
                    for house in other["houses"]:
                        for known in numbers_of(house[0]):
                            in_street[name][known].append((house[1], other))
            y, x = small_cell(position)
            around = [house for i in (-1, 0, 1) for j in (-1, 0, 1) for house in near.get((y + i, x + j), ())]
            if any(
                other is row or metres(position, place) < SAME_STREET for place, other in in_street[name][number]
            ) or any(metres(position, house[7]) < SAME_NUMBER and number in numbers_of(house[2]) for house in around):
                continue
            in_street[name][number].append((position, row))
            row["houses"].append((text, position, (postcode or "").strip().upper()))
            row["calculated"].add(text)
            self.calculated += 1

    def _finish(self):
        self.rows = sorted(self.rows.values(), key=lambda r: (-r["rank"], -len(r["points"]), r["name"], r["place"]))
        for i, row in enumerate(self.rows):
            row["id"] = i + 1
            row["position"] = nearest_to_middle(row["points"])

    def nearest(self, positions, osm):
        """
        For each position the most likely street of something that is there: the one of the nearest house number, or the
        nearest street, where larger ones have an advantage

        :param osm: of the objects, their own house number doesn't tell anything
        """
        ret = self._neighbours(positions, NEAR_HOUSE, osm)
        rest = [i for i in range(len(positions)) if ret[i] is None]
        for i, row in zip(rest, self._nearest_ways([positions[i] for i in rest], NEAR_STREET)):
            ret[i] = row
        return ret

    def _neighbours(self, positions, limit, osm=None):
        """For each position the street of the nearest house, or None. For `osm` see nearest()"""
        ret = [None] * len(positions)
        if not positions or not self.house_points:
            return ret
        tree = shapely.STRtree(points_of([house[0] for house in self.house_points]))
        best = {}
        for i, j in zip(*tree.query(points_of(positions), "dwithin", limit / scales_of(positions))):
            place, row, number = self.house_points[j]
            distance = metres(positions[i], place)
            own = osm and number == osm[i]
            if not own and distance <= limit and (distance, number) < best.get(i, (1e9, 0))[:2]:
                best[i] = distance, number, row
        for i, (_, _, row) in best.items():
            ret[i] = row
        return ret

    def main_roads_near(self, position, limit):
        """The numbers of the motorways and trunk roads that pass a position"""
        if isinstance(self._main_roads[0], list):
            self._main_roads = numpy.array(self._main_roads[0]).reshape(-1, 2), self._main_roads[1]
        points, refs = self._main_roads
        distance = numpy.hypot(points[:, 0] - position[0], (points[:, 1] - position[1]) * scale(position)) * 0.1112
        return sorted({ref for i in numpy.flatnonzero(distance < limit) for ref in refs[i]})

    def _nearest_ways(self, positions, limit, named=False):
        """
        For each position the nearest street that can have addresses, where larger ones have an advantage

        :param named: without the roads that only have a number
        """
        return [rows[0][1] if rows else None for rows in self._ways_near(positions, limit, named)]

    def _ways_near(self, positions, limit, named=False):
        """For each position the streets near it as (how well it fits, row), the best one is first"""
        ret = [()] * len(positions)
        ways = [way for way in self._lines if not (named and way[1])]
        if not positions or not ways:
            return ret
        lines = numpy.array([shapely.linestrings(way[3]) for way in ways])
        points, scales = points_of(positions), scales_of(positions)
        a, b = shapely.STRtree(lines).query(points, "dwithin", limit / scales)
        distances = shapely.distance(points[a], lines[b]) * scales[a]
        best = {}
        for i, j, distance in zip(a, b, distances):
            row, only_number, highway, _ = ways[j]
            # a street with a name is better than a number
            key = only_number, distance + MINOR.get(highway, 0), row["name"], row["place"]
            rows = best.setdefault(i, {})
            if id(row) not in rows or key < rows[id(row)][0]:
                rows[id(row)] = key, row
        for i, rows in best.items():
            ret[i] = sorted(rows.values(), key=lambda entry: entry[0])
        return ret


class PointsOfInterest:
    def __init__(self, objects, relation_pois, landmarks, streets, places, outline, region):
        self._types = kinds.ItemTypes()
        self._places = places
        lines, stations, kept = defaultdict(list), [], []
        same = defaultdict(list)  # relations that are there as a node or way already
        for poi in objects["pois"] + relation_pois:
            tag = kinds.choose_tag(poi)
            if tag is None:
                if kinds.is_tourist_line(poi):
                    lines[poi["names"]["name"]].append(poi)
                continue
            name = normalised(poi["names"].get("name"))
            if poi["kind"] == "r":
                # climbing areas are groups of rocks, each of them is there
                if tag == "sport=climbing":
                    continue
                other = next((p for p in same[name, tag] if within(poi["position"], p["position"], SAME_POI)), None)
                if name and other:
                    add_names(other["names"], poi["names"])
                    continue
            if name:
                same[name, tag].append(poi)
            if tag in ("railway=station", "railway=halt"):
                stations.append(poi)
            kept.append((poi, tag))
        rows = [self._row(poi, tag) for poi, tag in kept]
        rows += self._tourist_lines(lines, stations)
        rows += self._junctions(objects["junctions"], region.junction)
        for found in landmarks.missing(streets, [(row["name"], row["position"]) for row in rows]):
            tag = found["tag"]
            item = self._types.of(tag, dict([tag.split("=")]))
            rows.append(self._make(found["osm"] * 4 + OSM[found["kind"]], found["names"]["name"], found["names"], item,
                                   tag, found["position"], words=found["words"]))  # fmt: skip
        inside = outline.contains([row["position"] for row in rows])
        self.rows = [row for row, is_inside in zip(rows, inside) if is_inside]
        # by cells, so that the ones around a place are read together
        self.rows.sort(key=lambda row: (poi_cell(row["position"]), row["osm"]))

    @staticmethod
    def _make(osm, name, names, item, tag, position, **more):
        row = dict(osm=osm, name=name, names=names, item=item, tag=tag, position=position, details={}, house=None,
                   street=None, city=None, words=[])  # fmt: skip
        return row | more

    @staticmethod
    def _is_detail(tag, key, value):
        group, _, name = key.partition(":")
        if group == "socket":
            # which sockets a charger has, but not the notes about them
            return re.fullmatch(r"(?!type$)[a-z0-9_]+(:output)?", name)
        if group == "fuel":
            return tag == "amenity=fuel" and name in FUELS and value in ("yes", "no")
        return key not in SOME_DETAILS or tag in SOME_DETAILS[key]

    def _row(self, poi, tag):
        found = poi["details"] | {key: poi["tags"][key] for key in ("access",) if key in poi["tags"]}
        details = {key.replace("contact:", ""): found[key] for key in found if self._is_detail(tag, key, found[key])}
        name = poi["names"].get("name")
        return self._make(
            poi["osm"] * 4 + OSM[poi["kind"]], name, poi["names"], self._types.of(tag, poi["tags"]), tag,
            poi["position"], details=details, house=poi["house"], street=poi["street"], city=poi["city"],
            words=[details["brand"]] if name and "brand" in details else [])  # fmt: skip

    def _tourist_lines(self, lines, stations):
        """One row for each railway, at its station in the most important town"""
        rows = []
        for name, pieces in sorted(lines.items()):
            # one piece is a bridge or a tunnel, and a miniature railway is a toy
            if len(pieces) < 2 or "miniature" in normalised(name):
                continue
            own = [s for s in stations if any(within(s["position"], p["position"], 400) for p in pieces)]
            if own:
                position = min(own, key=lambda s: (self._places.nearest(s["position"]) or 0, s["osm"]))["position"]
            else:
                position = pieces[len(pieces) // 2]["position"]
            first = pieces[0]
            tag = "railway=" + first["tags"]["railway"]
            rows.append(self._make(first["osm"] * 4 + OSM[first["kind"]], name, first["names"], "", tag, position))
        return rows

    def _junctions(self, junctions, word):
        """One row for all exits of a motorway with the same number"""
        found = []
        for osm, junction in sorted(junctions.items()):
            # at the end of a motorway it is the one that the number belongs to
            roads = sorted(junction["roads"].items(), key=lambda r: (-STREET_RANK[r[0][0]], -r[1], r[0]))
            road = roads[0][0][1].split(";")[0] if roads else ""
            name, ref = junction["names"].get("name"), junction["ref"]
            if not (ref and road) and not name:
                continue
            for other in found:
                same = other["ref"] == ref if ref else not other["ref"] and other["names"].get("name") == name
                if other["road"] == road and same and within(other["points"][0], junction["position"], 3000):
                    other["points"].append(junction["position"])
                    add_names(other["names"], junction["names"])
                    break
            else:
                names = dict(junction["names"])
                found.append(dict(road=road, ref=ref, names=names, points=[junction["position"]], osm=osm))
        rows = []
        for exit in found:
            road, ref, names = exit["road"], exit["ref"], exit["names"]
            name, words = names.get("name"), [road]
            if ref and road:
                others = {key: value for key, value in names.items() if key != "name"}
                names = {"short_name": f"{road} J{ref}"}
                if name:
                    names["alt_name"] = name
                add_names(names, others)
                name = f"{road} {word} {ref}"
            if ref:
                words += [f"J{ref}", ref]
            position = nearest_to_middle(exit["points"])
            tag = "highway=motorway_junction"
            rows.append(self._make(exit["osm"] * 4, name, names, "highway_exit", tag, position, words=words))
        return rows


class Writer:
    def __init__(self, path, region):
        Path(path).unlink(missing_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("pragma journal_mode=off")
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self._words = []
        self._kinds = {}
        self._names = {f"name:{language}" for language in region.languages + ["en"]} | OTHER_NAMES
        self._types = kinds.ItemTypes()

    def insert(self, table, *values):
        self.db.execute(f"insert into {table} values({','.join('?' * len(values))})", values)

    def kind(self, item, tag):
        return self._kinds.setdefault((item, tag), len(self._kinds) + 1)

    def names(self, names, object, main, refs=()):
        """Writes the other names of an object. Returns all texts that it can be found with."""
        ret = [main]
        for key, value in sorted(names.items()):
            if key in self._names and value != main:
                self.insert("name", object, key.removeprefix("name:"), value)
                ret.append(value)
        refs = [ref for ref in refs if ref != main]
        if refs:
            self.insert("name", object, "ref", ";".join(refs))
        # "A 3" is found as "a3", too
        for ref in refs + ([main] if NUMBER_AS_NAME.fullmatch(main) else []):
            ret += [ref, ref.replace(" ", "")]
        return ret

    def words(self, row, texts, position, towns=()):
        words = dict.fromkeys(word for text in texts for word in normaliser.words(text))
        self._words.append((row, " ".join([*words, *map(town_word, towns), surroundings_word(position)])))

    def finish(self, region, build, detail_keys):
        self.db.executemany("insert into kind values(?,?,?)", [(i, *kind) for kind, i in self._kinds.items()])
        meta = {"region": region.id, "build": str(build), "normaliser": str(normaliser.VERSION)}
        meta |= {f"detail.{i}": key for key, i in detail_keys.items()}
        self.db.executemany("insert into meta values(?,?)", meta.items())
        self.db.executemany("insert into words(rowid, text) values(?,?)", sorted(self._words))
        self.db.execute("insert into words(words) values('optimize')")
        self.db.commit()
        self.db.execute("vacuum")
        self.db.execute("analyze")
        self.db.commit()
        self.db.close()


def add_relations(objects, shapes):
    """Adds the relations to the places and house numbers, and returns the ones that are points of interest"""
    pois = []
    place_nodes = {place["osm"]: place for place in objects["places"] if place["kind"] == "n"}
    for relation in objects["relations"].values():
        if not relation.keys() & {"place", "poi", "house"}:
            continue
        position = shapes.position(relation)
        if not position:
            continue  # the edge of the extract cuts it
        if "place" in relation:
            labels = [ref for kind, ref, role in relation["members"] if kind == "n" and role in ("label", "admin_centre")]
            node = next((place_nodes[ref] for ref in labels if ref in place_nodes), None)
            if node:
                add_names(node["names"], relation["names"])
            else:
                objects["places"].append(relation["place"] | {"position": position})
        if "poi" in relation:
            pois.append(relation["poi"] | {"position": position})
        if "house" in relation:
            house = relation["house"]
            objects["houses"].append((*house[:7], position, *house[8:]))  # its position wasn't known until now
    return pois


def write_places(writer, areas, places):
    used = Counter(id(row) for place in places.rows for row in areas.with_parents(place["area"]))
    rows = [row for row in areas.rows if used[id(row)]]
    for i, row in enumerate(rows):
        row["id"] = i + 1
    for row in rows:
        parent = row["parent"]["id"] if row["parent"] else None
        writer.insert("area", row["id"], row["name"], row["level"], parent, row["country"])
        writer.names(row["names"], row["id"] * 4 + 3, row["name"])
    types = kinds.ItemTypes()
    for row in places.rows:
        area, position = row["area"], row["position"]
        kind = writer.kind(types.of_place(row["place"], row["population"]), f"place={row['place']}")
        writer.insert(
            "place", row["id"], row["name"], kind, row["town"], area["id"] if area else None,
            row["population"] or None, row["postcode"], *position, poi_cell(position),
            row["osm"] * 4 + OSM[row["kind"]])  # fmt: skip
        texts = writer.names(row["names"], row["id"] * 4, row["name"])
        texts += places.names([row["town"]] if row["town"] else [])
        # States and counties are words of a place. Not the country, not municipalities, and nothing that has most of
        # the package in it.
        for parent in areas.with_parents(area):
            if 3 <= parent["level"] <= 7 and used[id(parent)] < len(places.rows) / 2:
                texts += [value for key, value in parent["names"].items() if key in places._shown_names]
        writer.words(row["id"] * 4, texts, position)


def write_streets(writer, streets, places):
    for row in streets.rows:
        number, position = row["id"], row["position"]
        postcodes = [code for code, _ in sorted(row["postcodes"].items(), key=lambda p: (-p[1], p[0]))]
        only = postcodes[0] if len(postcodes) == 1 else None
        # the ones of the numbers whose street is only a guess
        postcodes += sorted({house[2] for house in row["houses"]} - {"", *postcodes})
        writer.insert("street", number, row["name"], row["place"], only, *position)
        cities = sorted(row["cities"])
        towns = {town for city in [None, *cities] for town in places.town_ids(row["place"], city, position)}
        refs = [ref for ref, _ in sorted(row["refs"].items(), key=lambda r: (-r[1], r[0]))[:3]]
        texts = writer.names(row["names"], number * 4 + 1, row["name"], refs)
        near = [town for town in sorted(towns) if metres(places.rows[town - 1]["position"], position) <= FAR_TOWN]
        writer.words(number * 4 + 1, texts + places.names(sorted(towns)) + cities, position, near)
        writer.db.executemany("insert into street_way values(?,?)", [(way, number) for way in row["ways"]])
        if row["houses"]:
            houses = sorted(row["houses"], key=house_list.sort_key)
            cells = sorted({house_cell(house[1]) for house in houses})
            writer.db.executemany("insert into house_cell values(?,?)", [(cell, number) for cell in cells])
            packed = house_list.pack(position, houses, postcodes, row["calculated"])
            writer.insert("house", number, "|".join(postcodes) or None, packed)


def write_postcodes(writer, houses, places, pattern):
    positions = defaultdict(list)
    for house in houses:
        code = (house[6] or "").strip().upper()
        if re.fullmatch(pattern, code):
            positions[code].append(house[7])
    done = set()
    for code, points in sorted(positions.items()):
        short = code.replace(" ", "")
        if short in done:
            continue
        done.add(short)
        position = sum(p[0] for p in points) // len(points), sum(p[1] for p in points) // len(points)
        writer.insert("postcode", short, code if code != short else None, places.nearest(position), *position)
    return len(done)


def add_hours(rows, build):
    """Adds the evaluated opening hours, and prints for which there are none"""
    places = [(row, (row["details"]["opening_hours"], row["tag"] in kinds.UNTIL_LATE))
              for row in rows if "opening_hours" in row["details"]]  # fmt: skip
    # The first digits of the build are the date of the data. The result may not depend on the day of the build.
    results = hours.evaluate(sorted({text for _, text in places}), build[:8])
    left_out, differ = Counter(), 0
    for row, text in places:
        value, why = results[text]
        if value:
            row["details"]["hours"] = value
            differ += value.endswith("!")
        else:
            left_out[why] += 1
    print(f"opening hours: {len(places) - left_out.total()} of {len(places)} are evaluated, {differ} of these may differ "
          f"on some days. Without: {dict(left_out.most_common())}")  # fmt: skip


def add_plugs(rows):
    """Adds the plugs and powers of the charging stations in one form"""
    stations = [row for row in rows if row["tag"] == "amenity=charging_station"]
    unreadable = []
    for row in stations:
        value, wrong = plugs.plugs_of(row["details"])
        unreadable += wrong
        if value:
            row["details"]["plugs"] = value
    known = [row["details"]["plugs"] for row in stations if "plugs" in row["details"]]
    print(f"charging stations: {len(known)} of {len(stations)} have plugs, {sum(':' in value for value in known)} have a "
          f"power. These {len(unreadable)} can't be read: {sorted(unreadable)}")  # fmt: skip


def write_pois(writer, pois, streets, places):
    address = {osm: street for _, street, osm in streets.house_points}
    guessed = streets.nearest([row["position"] for row in pois.rows], [row["osm"] for row in pois.rows])
    detail_keys, sources = {}, Counter()
    for i, (row, guess) in enumerate(zip(pois.rows, guessed)):
        number, position = i + 1, row["position"]
        place = places.nearest(position)
        street = streets.named(row["street"], position) if row["street"] else address.get(row["osm"])
        # a number together with a guessed street would be a wrong address
        house = row["house"] if street else None
        sources["with the street of its address" if street else "with the nearest street" if guess else "without"] += 1
        street = street or guess
        writer.insert(
            "poi", number, row["name"], writer.kind(row["item"], row["tag"]), street["id"] if street else None, house,
            place, *position, poi_cell(position), row["osm"])  # fmt: skip
        for key, value in row["details"].items():
            writer.insert("detail", number, detail_keys.setdefault(key, len(detail_keys) + 1), value)
        if row["name"]:
            texts = writer.names(row["names"], number * 4 + 2, row["name"]) + row["words"]
            texts += places.names(places.town_ids(place, row["city"], position))
            writer.words(number * 4 + 2, texts + ([row["city"]] if row["city"] else []), position)
    print("streets of the points of interest:", dict(sorted(sources.items())))
    return detail_keys


def main(region_id, build, source, result):
    region = regions.find(region_id)
    with open(source, "rb") as file:
        objects = pickle.load(file)
    shapes = Relations(objects)
    outline = Region(region.outline())
    relation_pois = add_relations(objects, shapes)
    landmarks = Landmarks(objects, shapes)
    calculated = interpolation.calculate(objects.pop("number_lines"), objects["houses"])
    inside = outline.contains([house[7] for house in objects["houses"]])
    objects["houses"] = [house for house, is_inside in zip(objects["houses"], inside) if is_inside]
    inside = outline.contains([house[1] for house in calculated])
    calculated = [house for house, is_inside in zip(calculated, inside) if is_inside]
    areas = Areas(objects["relations"], shapes, region, outline)
    places = Places(objects["places"], region, outline, areas)
    print(f"{len(places.rows)} places. Islands that are only a line in the extract: {landmarks.islands}")
    streets = Streets(objects.pop("streets"), objects["houses"], calculated, places, outline)
    count = sum(len(row["houses"]) for row in streets.rows)
    print(f"{len(streets.rows)} streets, {count} house numbers, {streets.calculated} of these are calculated")
    print(f"house numbers without a street, and how one was found: {dict(streets.guesses.most_common())}")
    pois = PointsOfInterest(objects, relation_pois, landmarks, streets, places, outline, region)
    print(f"{len(pois.rows)} points of interest")
    add_hours(pois.rows, build)
    add_plugs(pois.rows)

    writer = Writer(result, region)
    write_places(writer, areas, places)
    write_streets(writer, streets, places)
    count = write_postcodes(writer, objects["houses"], places, region.postcode)
    print(f"{count} postcodes")
    detail_keys = write_pois(writer, pois, streets, places)
    writer.finish(region, build, detail_keys)


if __name__ == "__main__":
    main(*sys.argv[1:])
