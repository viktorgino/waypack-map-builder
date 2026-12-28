"""Finds out what a driver has to be told about cameras, school zones and trams, if more than one object says it.

    python3 -m waypack.alerts <region id> <number of the build, begins with YYYYMMDD of the data> <extract.osm.pbf>
                              <alerts.txt>

The profile for the tiles only sees one object at a time. It can't tell in which direction the vehicles drive that a camera
measures, how far a street is from a school, or whether a light rail is a tram somewhere else. So this program writes a
small table for it, with a line for each fact, and tabs between its parts:

    n123    direction     270               the camera measures vehicles that drive to the west
    n123    maxspeed      48                km/h, from the camera or from its relation
    n123    enforcement   average_speed     or traffic_signals. The other cameras are for the speed at their place.
    w456    hazard        school_zone       of a street
    w456    hours         480-540,900-960   when the zone counts, chapter 5 of the format, if somebody knows it
    w789    tram          yes               of a light rail

What isn't certain is left out: Navit warns of a camera without a direction in both of them.
"""

import math
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import shapely

from waypack import hours, opl, regions
from waypack.projection import METRES_PER_DEGREE, cosine, metres, project

CAMERAS = "n/highway=speed_camera", "r/type=enforcement"
SCHOOLS = "nwr/amenity=school", "w/hazard=school_zone", "w/maxspeed:variable=school_zone", "w/maxspeed:conditional"
TRAMS = ("w/railway=light_rail,tram",)  # with their nodes

KMH = 1.609344  # of one mph
MAX_MPH, MAX_KMH = 85, 160  # the highest limits of the world
# 20 to 70 mph in km/h, as somebody has written them who knows that a number without a unit is in km/h
SIGNS_IN_KMH = {round(number * KMH) for number in range(20, 71, 10)}

# Metres between the two places of a relation. If they are closer the direction is only rounding, and in a kilometre the
# road can turn.
CLOSEST, FARTHEST = 3, 1000
SAME_DIRECTION = 30  # degrees
# Metres. The streets that have a point so close to a camera are compared with its direction, and the ones that are as close
# to it as the nearest one can all be its street. Many cameras stand between the two sides of a road.
AROUND_CAMERA, AS_CLOSE = 300, 1
STREETS = {road + end for road in ("motorway", "trunk", "primary", "secondary", "tertiary") for end in ("", "_link")} | {
    "unclassified", "residential", "living_street"}  # fmt: skip

# The tags of a camera that can say what kind it is, and the words in them. SPECS is a make of average speed cameras. A
# limit in the text about a camera for red lights means that it is also for the speed.
KIND_TAGS = ("enforcement", "speed_camera", "speed_camera:type", "speed_camera_type", "maxspeed:enforcement",
             "enforcement:maxspeed", "type", "surveillance", "name", "ref", "description", "note", "notes")  # fmt: skip
AVERAGE, SIGNALS, SPEED = (re.compile(words, re.IGNORECASE) for words in
                           ("average|specs", "traffic_signals|red.?light", r"speed|\d ?mph"))  # fmt: skip
DENIED = re.compile(r"\b(not|no|isn't)\b[^.,;]*", re.IGNORECASE)  # "is not part of the average speed camera scheme"

# Metres. A limit for some hours can also be for something else than the school. One for flashing lights rarely is, and a zone
# begins long before the school: in Scotland one in four of its streets is farther than 100 m from it, and one in forty
# farther than 500 m. The next signs for something else are 6 km away from a school.
NEAR_SCHOOL, NEAR_SCHOOL_WITH_LIGHTS = 100, 500
MAX_LIMIT = 50  # km/h, a higher one isn't for children
# "20 mph @ flashing" and similar texts, also "20 mph @ ((Mo-Fr 08:20-09:15) AND signal)"
LIGHTS = re.compile(r"flash|light|\blit\b|sign|school", re.IGNORECASE)
YEAR = re.compile(r"\b20\d\d\b(?!:)")  # nobody limits a school zone to some years, but road works
MORNING, EVENING = 6 * 60, 19 * 60  # a limit at other times is for the night, against noise
DAY = 24 * 60
WEEKDAYS = 5 * DAY  # the week begins on Monday

# So many tram stops and crossings make a light rail a tram, because one or two can be a mistake, but only if it has fewer level
# crossings. In Great Britain the only one is the network of Manchester, with 885 of them and 124 level crossings. The metro of
# Newcastle and the Docklands Light Railway have none. The electric railway of the Isle of Man has 14, but 128 level crossings:
# it is a tram in the streets of a town and a railway everywhere else, and there a driver has to be told.
TRAM_PLACES = 3


def bearing(a, b):
    """Degrees from north, clockwise"""
    east = (b[1] - a[1]) * cosine((a[0] + b[0]) / 2e6)
    return math.degrees(math.atan2(east, b[0] - a[0])) % 360


def angle(a, b):
    return abs((a - b + 180) % 360 - 180)


def limit_of(text, unit, unit_is_sure=False):
    """
    :param unit: the one on the signs of the country, mph or km/h
    :param unit_is_sure: whether a number without a unit is in the one of the signs
    :return: a limit in km/h, or None if it can't be true

    A number without a unit is in km/h, that's a rule of OpenStreetMap. But where the signs are in mph most of these are
    only a forgotten "mph": of the 9 cameras in England 8 have the same number as the street beside them. So such a number
    only counts if it is one of the signs in km/h.
    """
    found = re.fullmatch(r"\s*(\d{1,3})\s*(mph|km/h)?\s*", text)
    if not found:
        return None
    number, own = int(found[1]), found[2]
    if (own or unit_is_sure and unit) == "mph":
        # there is no sign with 96 mph
        return round(number * KMH) if 0 < number <= MAX_MPH and number % 5 == 0 else None
    if not own and unit == "mph" and number not in SIGNS_IN_KMH:
        return None
    return number if 0 < number <= MAX_KMH else None


class Cameras:
    def __init__(self, unit):
        self._unit = unit
        self._tags, self._relations = {}, defaultdict(list)

    def add(self, kind, osm, tags, members, positions):
        if kind == "n" and tags.get("highway") == "speed_camera":
            self._tags[osm] = tags
        elif kind == "r" and tags.get("type") == "enforcement":
            nodes = [(ref, role) for member, ref, role in members if member == "n"]
            ends = [[positions.get(ref) for ref, own in nodes if own == role] for role in ("from", "to")]
            for ref in {ref for ref, role in nodes if role == "device"}:
                self._relations[ref].append((tags, *ends))

    def facts(self, extract, positions):
        directions = {}
        for osm, tags in self._tags.items():
            relations = self._relations[osm]
            of_speed, of_average = (
                [relation for relation in relations if kind in relation[0].get("enforcement", "").split(";")]
                for kind in ("maxspeed", "average_speed")
            )
            kind = self._kind(tags, [relation[0].get("enforcement", "") for relation in relations], of_speed)
            if kind:
                yield f"n{osm}", "enforcement", kind
            limit = self._limit(tags, [relation[0] for relation in of_speed + of_average])
            if limit:
                yield f"n{osm}", "maxspeed", str(limit)
            direction = self._direction([ends for _, *ends in of_speed])
            # the camera itself can say "both" or "10;190"
            if direction is not None and not re.search("both|;", tags.get("direction", "")):
                directions[osm] = direction
        for osm in agreeing(directions, positions, extract):
            yield f"n{osm}", "direction", str(directions[osm])

    def _limit(self, tags, relations):
        """The one of the camera itself, or the one that its relations agree on"""
        own = tags.get("maxspeed", "")
        limit = limit_of(own, self._unit)
        if limit or own and not own[0].isdigit():  # "Variable"
            return limit
        limits = {limit_of(relation["maxspeed"], self._unit) for relation in relations if "maxspeed" in relation}
        return limits.pop() if len(limits) == 1 else None

    @staticmethod
    def _kind(tags, others, of_speed):
        text = " ".join(DENIED.sub("", tags.get(key, "")) for key in KIND_TAGS)
        if AVERAGE.search(text):
            return "average_speed"
        if SIGNALS.search(text):
            # "Speed and red light camera"
            return None if of_speed or SPEED.search(SIGNALS.sub("", text)) else "traffic_signals"
        if of_speed or not others:
            return None
        text = " ".join(others)
        return "average_speed" if AVERAGE.search(text) else "traffic_signals" if SIGNALS.search(text) else None

    @staticmethod
    def _direction(relations):
        """The one in which the vehicles drive, if all relations have the same one"""
        found = []
        for begins, ends in relations:
            if len(begins) != 1 or len(ends) != 1 or not begins[0] or not ends[0]:
                return None
            if not CLOSEST <= metres(begins[0], ends[0]) <= FARTHEST:
                return None
            found.append(bearing(begins[0], ends[0]))
        if not found or any(angle(found[0], other) > SAME_DIRECTION for other in found):
            return None
        return round(found[0]) % 360


def one_way(tags):
    """1 or -1 for the direction in which everybody drives, 0 if both are allowed"""
    if "oneway" in tags:
        return {"yes": 1, "true": 1, "1": 1, "-1": -1, "reverse": -1}.get(tags["oneway"], 0)
    return int(tags["highway"] == "motorway" or tags.get("junction") in ("roundabout", "circular"))


def agreeing(directions, positions, extract):
    """
    The cameras that don't measure against a one-way street. If one does, somebody has swapped the ends of its relation, or
    has put it on the wrong side of the road, and nobody knows which. An app wouldn't tell anybody about it.

    :param directions: {camera: degrees}
    """
    if not directions:
        return
    boxes = []
    for lat, lng in (positions[osm] for osm in directions):
        up = AROUND_CAMERA / METRES_PER_DEGREE
        right = up / cosine(lat / 1e6)
        boxes.append(shapely.box(lng / 1e6 - right, lat / 1e6 - up, lng / 1e6 + right, lat / 1e6 + up))
    parts, bearings, nodes = [], [], {}  # of the streets, from point to point. The bearing is None if both are allowed.
    with tempfile.TemporaryDirectory() as folder:
        around, outline = Path(folder) / "cameras.osm.pbf", Path(folder) / "cameras.geojson"
        shape = shapely.union_all(boxes)
        shape = shapely.MultiPolygon([shape]) if shape.geom_type == "Polygon" else shape
        outline.write_text(shapely.to_geojson(shape), encoding="utf-8")
        subprocess.run(["osmium", "extract", "--no-progress", "--strategy", "complete_ways", "--polygon", outline,
                        "--output", around, extract], check=True)  # fmt: skip
        for kind, osm, tags, fields in opl.objects(around, "w/highway"):
            if kind == "n":
                nodes[osm] = opl.position(fields)
            elif kind == "w" and tags.get("highway") in STREETS:
                line = [nodes[node] for node in opl.nodes_of(fields) if nodes.get(node)]
                way = one_way(tags)
                for a, b in zip(line, line[1:]):
                    parts.append(shapely.LineString([project(a), project(b)]))
                    bearings.append((bearing(a, b) if way > 0 else bearing(b, a)) if way else None)
    tree = shapely.STRtree(parts)
    for osm, direction in directions.items():
        place, scale = shapely.Point(project(positions[osm])), cosine(positions[osm][0] / 1e6)
        near = tree.query_nearest(place, max_distance=AROUND_CAMERA / scale) if parts else ()
        if len(near):
            reach = parts[near[0]].distance(place) + AS_CLOSE / scale
            near = tree.query(place, predicate="dwithin", distance=reach)
        here = [bearings[i] for i in near]
        if not here or any(way is None or angle(way, direction) <= 90 for way in here):
            yield osm


def conditions(text, unit):
    """The parts of `maxspeed:conditional` as (km/h, condition): "20 mph @ (Mo-Fr 08:00-09:00); 30 mph @ wet" """
    for limit, inside, condition in re.findall(r"([^@;]+)@\s*(?:\(((?:[^()]|\([^()]*\))*)\)|([^;]*))", text):
        number = limit_of(limit, unit, True)
        if number:
            yield number, (inside or condition).strip()


def times_and_lights(condition):
    """(the times or None, whether there are lights as well) of a condition like "(Mo-Fr 08:20-09:15) AND signal" """
    parts = re.split(r"\s+AND\s+", condition, flags=re.IGNORECASE)
    others = [re.sub(r"^\((.*)\)$", r"\1", part.strip()) for part in parts if not LIGHTS.search(part)]
    return " AND ".join(others) or None, len(others) < len(parts)


def is_for_school(value):
    """Whether all times of a value `hours` are during the day from Monday to Friday, like the way to school"""
    ranges = [tuple(map(int, pair)) for pair in re.findall(r"(\d+)-(\d+)(?=[,|!]|$)", value)]
    return bool(ranges) and all(begin < WEEKDAYS and begin % DAY >= MORNING and end - begin + begin % DAY <= EVENING
                                for begin, end in ranges)  # fmt: skip


class Schools:
    def __init__(self, date, unit):
        self._date, self._unit = date, unit
        self._shapes = []
        self._streets = {}  # tags and nodes
        self._ways = {}  # the nodes of the ones that can be a part of a school

    def add(self, kind, osm, tags, members, positions):
        if kind == "w":
            nodes = [node for node in members if positions.get(node)]
            if "highway" in tags and len(nodes) > 1 and any(key in tags for key in
                                                            ("hazard", "maxspeed:variable", "maxspeed:conditional")):  # fmt: skip
                self._streets[osm] = tags, nodes
            self._ways[osm] = nodes
        if tags.get("amenity") == "school":
            if kind == "r":
                parts = [self._ways.get(ref, ()) for member, ref, _ in members if member == "w"]
            else:
                parts = [[osm] if kind == "n" else self._ways[osm]]
            self._shapes += [self._shape(nodes, positions) for nodes in parts if nodes]

    @staticmethod
    def _shape(nodes, positions):
        points = [project(positions[node]) for node in nodes if positions.get(node)]
        if len(points) < 2:
            return shapely.MultiPoint(points)
        return shapely.Polygon(points) if len(points) > 3 and points[0] == points[-1] else shapely.LineString(points)

    def facts(self, positions):
        times = self._times()
        zones = {osm for osm, (tags, _) in self._streets.items()
                 if "school_zone" in (tags.get("hazard"), tags.get("maxspeed:variable"))}  # fmt: skip
        # the others are only for a school if there is one
        tree = shapely.STRtree(self._shapes)
        for osm in times.keys() - zones:
            nodes = self._streets[osm][1]
            reach = (NEAR_SCHOOL if times[osm] else NEAR_SCHOOL_WITH_LIGHTS) / cosine(positions[nodes[0]][0] / 1e6)
            if len(tree.query(self._shape(nodes, positions), predicate="dwithin", distance=reach)):
                zones.add(osm)
        # a street that only goes on with the same times is a part of the zone, however far away the school is
        found = zones
        while found:
            ends = {(times[osm], node) for osm in found if times.get(osm) for node in self._streets[osm][1]}
            found = {osm for osm in times.keys() - zones
                     if times[osm] and any((times[osm], node) in ends for node in self._streets[osm][1])}  # fmt: skip
            zones |= found
        for osm in zones:
            yield f"w{osm}", "hazard", "school_zone"
            if times.get(osm):
                yield f"w{osm}", "hours", times[osm]

    def _times(self):
        """
        {street: its hours, or None if nobody knows them} for the limits that can be for a school

        It only has hours if they are the only ones: an app is silent at all other times, but without any hours it takes the
        usual ones of schools. If a zone needs lights as well, it never counts outside of its hours.
        """
        parts = {}
        for osm, (tags, _) in self._streets.items():
            usual = limit_of(tags.get("maxspeed", ""), self._unit, True) or math.inf
            parts[osm] = [times_and_lights(condition) for limit, condition in
                          conditions(tags.get("maxspeed:conditional", ""), self._unit)
                          if limit <= MAX_LIMIT and limit < usual]  # fmt: skip
        texts = sorted({(text, False) for found in parts.values() for text, _ in found if text and not YEAR.search(text)})
        values = {text: value for (text, _), (value, _) in hours.evaluate(texts, self._date).items()} if texts else {}
        ret = {}
        for osm, found in parts.items():
            known = {values.get(text) for text, _ in found}
            is_known = [value is not None and is_for_school(value) for value in known]
            if any(is_known) or any(lights for _, lights in found):
                ret[osm] = known.pop() if is_known == [True] else None
        return ret


class Trams:
    def __init__(self):
        self._places, self._level_crossings, self._ways, self._parents = set(), set(), {}, {}

    def _network(self, node):
        """A node that is the same for all tracks that are connected"""
        parents = self._parents
        while parents.setdefault(node, node) != node:
            parents[node] = parents[parents[node]]
            node = parents[node]
        return node

    def add(self, kind, osm, tags, members, positions):
        railway = tags.get("railway", "")
        if kind == "n" and railway.startswith("tram_"):
            self._places.add(osm)
        elif kind == "n" and railway == "level_crossing":
            self._level_crossings.add(osm)
        elif kind == "w" and railway in ("light_rail", "tram") and members:
            self._ways[osm] = railway, members
            for node in members:
                self._parents[self._network(node)] = self._network(members[0])

    def facts(self):
        networks = defaultdict(set)
        for _, nodes in self._ways.values():
            networks[self._network(nodes[0])].update(nodes)
        trams = set()
        for network, nodes in networks.items():
            places = len(self._places & nodes)
            if places >= TRAM_PLACES and places > len(self._level_crossings & nodes):
                trams.add(network)
        for osm, (railway, nodes) in self._ways.items():
            if railway == "light_rail" and self._network(nodes[0]) in trams:
                yield f"w{osm}", "tram", "yes"


def read(extract, date, unit):
    """:return: all facts"""
    positions = {}
    cameras, schools, trams = Cameras(unit), Schools(date, unit), Trams()
    for kind, osm, tags, fields in opl.objects(extract, *CAMERAS, *SCHOOLS, *TRAMS):
        if kind == "n":
            positions[osm] = opl.position(fields)
            members = ()
        else:
            members = opl.nodes_of(fields) if kind == "w" else opl.members_of(fields)
        for collection in (cameras, schools, trams):
            collection.add(kind, osm, tags, members, positions)
    return [*cameras.facts(extract, positions), *schools.facts(positions), *trams.facts()]


def main(region_id, build, extract, result):
    facts = sorted(read(extract, build[:8], regions.find(region_id).limits))
    Path(result).write_text("".join("\t".join(fact) + "\n" for fact in facts), encoding="utf-8", newline="\n")
    names = [name if value.isdigit() or name in ("hours", "tram") else f"{name} {value}" for _, name, value in facts]
    print(", ".join(f"{names.count(name)} {name}" for name in sorted(set(names))) or "nothing")


if __name__ == "__main__":
    main(*sys.argv[1:])
