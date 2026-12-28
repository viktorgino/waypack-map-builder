"""Finds out what a driver has to be told about cameras, school zones and trams, if more than one object says it.

    python3 -m waypack.alerts <number of the build, begins with YYYYMMDD of the data> <extract.osm.pbf> <alerts.txt>

The profile for the tiles only sees one object at a time. It can't tell in which direction the vehicles drive that a camera
measures, how far a street is from a school, or whether a light rail is a tram somewhere else. So this program writes a
small table for it, with a line for each fact, and tabs between its parts:

    n123    direction     270               the camera measures vehicles that drive to the west
    n123    maxspeed      30 mph            as it is in OpenStreetMap, of a camera that has no limit itself
    n123    enforcement   average_speed     or traffic_signals. The other cameras are for the speed at their place.
    w456    hazard        school_zone       of a street
    w456    hours         480-540,900-960   when the zone counts, chapter 5 of the format, if somebody knows it
    w789    tram          yes               of a light rail

What isn't certain is left out: Navit warns of a camera without a direction in both of them.
"""

import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import shapely

from waypack import hours, opl
from waypack.projection import cosine, metres, project

CAMERAS = "n/highway=speed_camera", "r/type=enforcement"
SCHOOLS = "nwr/amenity=school", "w/hazard=school_zone", "w/maxspeed:variable=school_zone", "w/maxspeed:conditional"
TRAMS = ("w/railway=light_rail,tram",)  # with their nodes

# Metres between the two places of a relation. If they are closer the direction is only rounding, and in a kilometre the
# road can turn.
CLOSEST, FARTHEST = 3, 1000
SAME_DIRECTION = 30  # degrees
# The tags of a camera that can say what kind it is, and the words in them. SPECS is a make of average speed cameras.
KIND_TAGS = ("enforcement", "speed_camera", "speed_camera:type", "speed_camera_type", "maxspeed:enforcement",
             "enforcement:maxspeed", "type", "description")  # fmt: skip
AVERAGE, SIGNALS, SPEED = (re.compile(words, re.IGNORECASE) for words in ("average|specs", "traffic_signals|red.?light", "speed"))

# Metres. A limit for some hours can also be for something else than the school. One for flashing lights rarely is, and a zone
# begins long before the school: in Scotland one in four of its streets is farther than 100 m from it, and one in forty
# farther than 500 m. The next signs for something else are 6 km away from a school.
NEAR_SCHOOL, NEAR_SCHOOL_WITH_LIGHTS = 100, 500
MAX_LIMIT = 50  # km/h, a higher one isn't for children
# "20 mph @ flashing" and similar texts
LIGHTS = re.compile(r"flash|light|\blit\b|sign|school", re.IGNORECASE)
MORNING, EVENING = 6 * 60, 19 * 60  # a limit at other times is for the night, against noise
DAY = 24 * 60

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


class Cameras:
    def __init__(self):
        self._tags, self._relations = {}, defaultdict(list)

    def add(self, kind, osm, tags, members, positions):
        if kind == "n" and tags.get("highway") == "speed_camera":
            self._tags[osm] = tags
        elif kind == "r" and tags.get("type") == "enforcement":
            nodes = [(ref, role) for member, ref, role in members if member == "n"]
            ends = [[positions.get(ref) for ref, own in nodes if own == role] for role in ("from", "to")]
            for ref in {ref for ref, role in nodes if role == "device"}:
                self._relations[ref].append((tags, *ends))

    def facts(self):
        for osm, tags in self._tags.items():
            relations = self._relations[osm]
            of_speed = [relation for relation in relations if "maxspeed" in relation[0].get("enforcement", "").split(";")]
            kind = self._kind(tags, [relation[0].get("enforcement", "") for relation in relations], of_speed)
            if kind:
                yield f"n{osm}", "enforcement", kind
            limits = {relation[0]["maxspeed"] for relation in of_speed if "maxspeed" in relation[0]}
            if "maxspeed" not in tags and len(limits) == 1:
                yield f"n{osm}", "maxspeed", limits.pop()
            direction = self._direction([ends for _, *ends in of_speed])
            if direction is not None:
                yield f"n{osm}", "direction", str(direction)

    @staticmethod
    def _kind(tags, others, of_speed):
        text = " ".join(tags.get(key, "") for key in KIND_TAGS)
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


def conditions(text):
    """The parts of `maxspeed:conditional` as (km/h, condition): "20 mph @ (Mo-Fr 08:00-09:00); 30 mph @ wet" """
    for limit, inside, condition in re.findall(r"([^@;]+)@\s*(?:\(((?:[^()]|\([^()]*\))*)\)|([^;]*))", text):
        number = re.fullmatch(r"(\d+)\s*(mph|km/h)?", limit.strip())
        if number:
            yield int(number[1]) * (1.609344 if number[2] == "mph" else 1), (inside or condition).strip()


def is_in_daytime(value):
    """Whether all times of a value `hours` are during the day, like the way to school"""
    ranges = [tuple(map(int, pair)) for pair in re.findall(r"(\d+)-(\d+)(?=[,|!]|$)", value)]
    return bool(ranges) and all(begin % DAY >= MORNING and end - begin + begin % DAY <= EVENING for begin, end in ranges)


class Schools:
    def __init__(self, date):
        self._date = date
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
        for osm in zones:
            yield f"w{osm}", "hazard", "school_zone"
            if times.get(osm):
                yield f"w{osm}", "hours", times[osm]

    def _times(self):
        """{street: its hours, or None if it only says that there are lights} for the limits that can be for a school"""
        parts = {osm: [condition for limit, condition in conditions(tags.get("maxspeed:conditional", "")) if limit <= MAX_LIMIT]
                 for osm, (tags, _) in self._streets.items()}  # fmt: skip
        texts = sorted({(text, False) for found in parts.values() for text in found if not LIGHTS.search(text)})
        values = {text: value for (text, _), (value, _) in hours.evaluate(texts, self._date).items()} if texts else {}
        ret = {}
        for osm, found in parts.items():
            known = {values[text] for text in found if values.get(text) and is_in_daytime(values[text])}
            if known or any(LIGHTS.search(text) for text in found):
                ret[osm] = known.pop() if len(known) == 1 else None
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


def read(extract, date):
    """:return: all facts"""
    positions = {}
    cameras, schools, trams = Cameras(), Schools(date), Trams()
    for kind, osm, tags, fields in opl.objects(extract, *CAMERAS, *SCHOOLS, *TRAMS):
        if kind == "n":
            positions[osm] = opl.position(fields)
            members = ()
        else:
            members = opl.nodes_of(fields) if kind == "w" else opl.members_of(fields)
        for collection in (cameras, schools, trams):
            collection.add(kind, osm, tags, members, positions)
    return [*cameras.facts(), *schools.facts(positions), *trams.facts()]


def main(build, extract, result):
    facts = sorted(read(extract, build[:8]))
    # a limit is written by a stranger
    lines = ["\t".join(fact) for fact in facts if fact[2].strip() and fact[2].isprintable()]
    Path(result).write_text("".join(line + "\n" for line in lines), encoding="utf-8", newline="\n")
    names = [name if value.isdigit() or name in ("maxspeed", "hours", "tram") else f"{name} {value}" for _, name, value in facts]
    print(", ".join(f"{names.count(name)} {name}" for name in sorted(set(names))) or "nothing")


if __name__ == "__main__":
    main(*sys.argv[1:])
