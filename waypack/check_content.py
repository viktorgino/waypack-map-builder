"""Checks whether everything is in a package that has to be there, chapter 5 ("Every town has to be found") and others.

    python3 -m waypack.check_content <region id> <extract.osm.pbf> <package folder> <download folder> <counts.json>

What is known about the region is in regions/<id>/checks.json and known.json, which should come from other sources than
OpenStreetMap.
The last file is a result: how much of everything there is, for comparing the next build with it.
All checks are run, and any that fails stops the build.
"""

import datetime
import json
import math
import random
import subprocess
import sys
import tempfile
from array import array
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

import numpy
import shapely

from waypack import counts, house_list, lost_areas, normaliser, opl, pmtiles, regions, vector_tile, week
from waypack.check_package import open_search
from waypack.normaliser import normalised
from waypack.package import DOWNLOADS, PARTS
from waypack.projection import metres, position_in
from waypack.routing import valhalla_program
from waypack.tiles import LEVELS, PROFILE

ADDRESSES, ENOUGH_ADDRESSES = 1000, 0.99
NAMES = 1000  # so many random streets and points of interest are looked for
FAR_TOWN = 25_000  # metres, a district isn't farther away from its town
FAR_WORD = 30_000  # nor is a street that is listed for a town
IN_A_COUNTY = 0.99  # of the villages and towns. Rocks and islets are in none, and the county of some islands lacks them.
NEAR_HOUSE = 15  # metres, from a position to the house number that is its address
KNOWN_TOWN = 3000  # metres, the middle of a large town isn't the same for everybody
KNOWN_ADDRESS = 300
# So many things of known.json may be missing: mappers rename a shop, or somebody deletes an island. With more of them
# something is wrong with the map. At least three may be, so that a small list isn't stricter than a large one.
KNOWN_MISSING, FEW_MISSING = 0.1, 3
# Of one kind, for example of the stations, more can be missing by chance. But two that are more than a third of their
# kind are too many, otherwise nobody would notice a map without any station.
KIND_MISSING, FEW_OF_KIND = 1 / 3, 1
NEAR_STREET = 1000  # metres, from a known position to the middle of the nearest street
# Parts of the time that others give for a route. They think of other traffic than Valhalla. Without speed limits, or with
# kilometres instead of miles, the time would be farther away.
DRIVING_TIME = 0.7, 1.35
LABEL = 200
FIRST_HITS = 10
RARE = 20  # so few lines of a type can all be too short for the next level
NUMBERS = 10  # the first level at which roads have their numbers
SAME_POINT = 1  # metre, between a node and its label
# The largest download for an extract, if there is no other map of the region to compare with. Wales, Scotland and England
# need 1.00 to 1.08 times their extracts. In a small region single things count more, and the Isle of Man needs 1.15
# times. So there is a fixed part, which leaves some room there and doesn't matter for a large region. If somebody forgot
# to compress the routes, or everything was in the tiles twice, each of these maps would still be too large.
EXTRACT_FACTOR, FIXED_SIZE = 1.15, 1_000_000
BORDERS = 500  # so many random parts of borders are looked for
ON_A_LINE = 8  # units of a tile, from a point of a line to the same line in the tile
# So many random tiles are compared with the extract. When Tilemaker lost areas, 25 were wrong in 500 tiles of Wales. For
# England this takes nine minutes with one processor core.
AREA_TILES = 500
# Some areas may be different there: three, and one more for each 5,000 pieces. They are mapped wrong, and Tilemaker and
# osmium understand them differently, for example without an outer line, or with two that cover each other. One in
# 130,000 pieces is like that in Wales, but one in 30,000 in a large English city, so that could be four in the tiles of
# England. When Tilemaker lost areas it was one in 1,500 in Wales, and one in 400 in England.
STRANGE_AREAS, PIECES_PER_STRANGE_AREA = 3, 5_000
# These are only for the search, and only the languages of the region are on the map as well
SEARCH_NAMES = ("alt_name", "old_name", "short_name", "loc_name", "official_name")


class Checks:
    def __init__(self):
        self.failed = []

    def result(self, name, wrong, total):
        """:param wrong: descriptions of what is wrong"""
        # a check that has found nothing to look at says nothing about the map
        state = "failed" if wrong else "ok" if total else "none"
        print(f"{state:6} {name}: {total - len(wrong)} of {total}")
        for text in wrong[:20]:
            print(f"       {text}")
        if wrong:
            self.failed.append(name)


class Search:
    """Asks the index in the way of Navit"""

    def __init__(self, path):
        self.db = open_search(path)
        self.places = defaultdict(list)  # by name: positions
        for row, name in self.db.execute("select id, name from place"):
            self.places[name].append(row)
        for row, names in self.db.execute("select object >> 2, name from name where object & 3 = 0"):
            for name in filter(None, map(str.strip, names.split(";"))):
                self.places[name].append(row)
        self.positions = {i: (lat, lng) for i, lat, lng in self.db.execute("select id, lat, lng from place")}

    def details(self, key):
        """[(name, position, value)] of the points of interest that have a detail"""
        sql = ("select poi.name, lat, lng, detail.value from detail join meta on meta.key = 'detail.' || detail.key "
               "join poi on poi.id = detail.poi where meta.value = ?")  # fmt: skip
        return [(name, (lat, lng), value) for name, lat, lng, value in self.db.execute(sql, (key,))]

    def rows(self, text, kind, more="", limit=-1):
        query = " ".join(f'"{word}"' for word in normaliser.words(text))
        sql = f"select rowid >> 2 from words where words match ? and rowid & 3 = ? {more} order by rowid limit ?"
        return [row for (row,) in self.db.execute(sql, (query, kind, limit))] if query else []

    def houses(self, street):
        sql = "select postcodes, list, name, lat, lng from house join street on street = id where id = ?"
        row = self.db.execute(sql, (street,)).fetchone()
        if not row:
            return "", []
        postcodes, packed, name, lat, lng = row
        return name, house_list.unpack(packed, (lat, lng), (postcodes or "").split("|"))

    def address(self, number, street, town, position, limit):
        """Whether an address is found at its position"""
        for row in self.rows(f"{street} {town}", 1):
            name, houses = self.houses(row)
            if normalised(name) == normalised(street) and any(
                house[0] == number and metres(house[1], position) < limit for house in houses
            ):
                return True
        return False

    def addresses_at(self, position):
        """The nearest house numbers, as pairs of street and number"""
        reach_y = math.ceil(NEAR_HOUSE / 0.1112)
        reach_x = math.ceil(reach_y / math.cos(math.radians(position[0] / 1e6)))
        line, column = position[0] + 90_000_000, position[1] + 180_000_000
        cells = [y * 72_000 + x
                 for y in range((line - reach_y) // 5000, (line + reach_y) // 5000 + 1)
                 for x in range((column - reach_x) // 5000, (column + reach_x) // 5000 + 1)]  # fmt: skip
        marks = ",".join("?" * len(cells))
        found = []
        for (street,) in self.db.execute(f"select distinct street from house_cell where cell in ({marks})", cells):
            name, houses = self.houses(street)
            # like Navit, which says nothing about a tapped place if its number is only calculated
            found += [(metres(house[1], position), normalised(name), house[0]) for house in houses if not house[3]]
        best = min((distance for distance, *_ in found), default=NEAR_HOUSE + 1)
        # several flats are at the same position
        return {(name, number) for distance, name, number in found if distance <= best + 1 and best <= NEAR_HOUSE}


class Nodes:
    """The positions of nodes, 16 bytes for each. An extract has them in the order of their ids."""

    def __init__(self):
        self._ids, self._positions = array("q"), array("i")

    def add(self, osm, lat, lng):
        if self._ids and osm <= self._ids[-1]:
            raise SystemExit("The extract isn't sorted")
        self._ids.append(osm)
        self._positions.extend((lat, lng))

    def get(self, ids):
        """The positions of the ones that are there"""
        ret = []
        for osm in ids:
            i = bisect_left(self._ids, osm)
            if i < len(self._ids) and self._ids[i] == osm:
                ret.append((self._positions[2 * i], self._positions[2 * i + 1]))
        return ret


def middle(positions):
    """The middle of the smallest box around them, in a list that is empty if there are none"""
    return [tuple((min(numbers) + max(numbers)) // 2 for numbers in zip(*positions))] if positions else []


def read_text(extract, name_keys):
    """
    Reads an extract by another way than extract.py, with the program osmium and its format OPL

    :param name_keys: the tags with other names than the main one
    :return: the places as (kind, id, tags, positions), the complete addresses as (number, street, town, one
             position, whether it is a node), the administrative areas as (level, name, position of their centre), the
             other names of streets as (way, name), and the borders on land as (type in the tiles, way, a point of it)
    """
    nodes, ways, places, addresses, areas, streets = Nodes(), {}, [], [], [], []
    at_sea, borders = set(), {}
    filters = ("nwr/place", "nwr/addr:housenumber", "r/boundary=administrative", *("w/" + key for key in name_keys))
    for kind, osm, tags, fields in opl.objects(extract, *filters):
        members = []
        if kind == "n" and (position := opl.position(fields)):
            nodes.add(osm, *position)
            members = [osm]
        elif kind == "w":
            members = array("q", opl.nodes_of(fields))
            ways[osm] = members
            if tags.get("maritime") in ("yes", "true", "1") or tags.get("natural") == "coastline":
                at_sea.add(osm)
        elif kind == "r":
            own = opl.members_of(fields)
            if tags.get("boundary") == "administrative" and tags.get("admin_level") in ("2", "3", "4"):
                for way in (ref for member, ref, _ in own if member == "w"):
                    if way in ways and way not in at_sea and borders.get(way) != "border_country":
                        borders[way] = "border_country" if tags["admin_level"] == "2" else "border_state"
            for member, ref, _ in own:
                if member == "w" and ref not in ways:
                    members = []  # it is cut off by the extract
                    break
                members += [ref] if member == "n" else ways[ref] if member == "w" else []
            if tags.get("boundary") == "administrative" and tags.get("name"):
                centre = [ref for member, ref, role in own if member == "n" and role in ("admin_centre", "label")]
                positions = nodes.get(centre)[:1] or middle(nodes.get(members))
                areas += [(tags.get("admin_level"), tags["name"], position) for position in positions]
        if tags.get("place"):
            places.append((kind, osm, tags, nodes.get(members)))
        if kind == "w" and tags.get("highway"):
            streets += [(osm, tags[key]) for key in name_keys if tags.get(key)]
        number, street, town = (tags.get("addr:" + key, "").strip() for key in ("housenumber", "street", "city"))
        if number and street and town:
            addresses += [(number, street, town, position, kind == "n") for position in nodes.get(members[:1])]
    middles = [(kind, way, nodes.get(ways[way][len(ways[way]) // 2 :][:1])) for way, kind in sorted(borders.items())]
    return places, addresses, areas, streets, [(kind, way, *position) for kind, way, position in middles if position]


def check_places(checks, search, region, inside, places):
    """1. each place of the extract is there, 2. it is found by each of its names"""
    keys = ["name", *region.shown_names]
    rows = {osm: row for osm, row in search.db.execute("select osm, id from place")}
    wrong, total, lost, names_total = [], 0, [], 0
    for kind, osm, tags, positions in places:
        names = [tags[key] for key in keys if tags.get(key)]
        if tags.get("place", "no") in ("no", "yes") or not names or not positions or not inside(positions).all():
            continue
        total += 1
        # its own row, or the one of a node with the same name in it
        own = rows.get(osm * 4 + "nwr".index(kind))
        same = [own] if own else [row for row in search.places.get(names[0], ()) if
                                  metres(search.positions[row], positions[0]) < 5000 + spread(positions)]  # fmt: skip
        if not same:
            wrong.append(f"{kind}{osm} {names[0]}")
            continue
        # the names are the ones of the extract, because the index can't tell which ones it lacks
        for name in dict.fromkeys(names + [tags[key] for key in SEARCH_NAMES if tags.get(key)]):
            if normaliser.words(name):
                names_total += 1
                if not any(search.rows(name, 0, f"and rowid = {row * 4}") for row in same):
                    lost.append(f"{kind}{osm} {name}")
    checks.result("places of the extract are in the index", wrong, total)
    checks.result("places are found by all of their names", lost, names_total)


def spread(positions):
    lat, lng = [p[0] for p in positions], [p[1] for p in positions]
    return metres((min(lat), min(lng)), (max(lat), max(lng)))


def check_towns(checks, search):
    """A district belongs to a town near it, and only streets near a town are listed for it"""
    wrong, total = [], 0
    for row, name, town in search.db.execute("select id, name, town from place where town is not null"):
        total += 1
        distance = metres(search.positions[row], search.positions[town])
        if distance > FAR_TOWN:
            wrong.append(f"{name} belongs to a place that is {distance / 1000:.0f} km away")
    checks.result("districts are near their towns", wrong, total)

    streets = {row: (name, (lat, lng)) for row, name, lat, lng in
               search.db.execute("select id, name, lat, lng from street")}  # fmt: skip
    wrong, total = [], 0
    for place, position in search.positions.items():
        for (row,) in search.db.execute("select rowid >> 2 from words where words match ?", (f'"\ue001{place}"',)):
            total += 1
            name, middle = streets[row]
            if metres(middle, position) > FAR_WORD:
                wrong.append(f"{name} is listed for the place {place}")
    checks.result("streets are near the towns that they are listed for", wrong, total)


def check_areas(checks, search, region, inside, areas, known):
    """The names of state and county are right, compared with the official outline and with a list"""
    db, names, parents = search.db, defaultdict(set), {}
    for row, name, level, parent in db.execute("select id, name, level, parent from area"):
        parents[row] = level, parent
        names[row].add(normalised(name))
    for row, name in db.execute("select object >> 2, name from name where object & 3 = 3"):
        names[row].add(normalised(name))
    of_place = dict(db.execute("select id, area from place"))

    def around(place):
        """The areas that a place is in, as (level, id)"""
        ret, row = [], of_place[place]
        while row is not None:
            level, parent = parents[row]
            ret.append((level, row))
            row = parent
        return ret

    own = {row for row in parents if normalised(region.name["en"]) in names[row]}
    rows = [row for row, is_inside in zip(of_place, inside(list(search.positions.values()))) if is_inside]
    outside = [row for row in rows if not own & {area for _, area in around(row)}]
    # the official border can be a few metres beside the simple one that is used here
    wrong = [f"{len(outside)} places aren't in {region.name['en']}"] if len(outside) > len(rows) / 1000 else []
    checks.result("the places are in the area of the region", wrong, 1)
    settled = "('place=city', 'place=town', 'place=village', 'place=suburb')"
    settled = {row for (row,) in db.execute(f"select p.id from place p join kind k on k.id = kind where tag in {settled}")}
    rows = [row for row in rows if row in settled]
    count = sum(any(5 <= level <= 8 for level, _ in around(row)) for row in rows)
    wrong = [f"{len(rows) - count} of {len(rows)} are in none"] if count < IN_A_COUNTY * len(rows) else []
    checks.result("towns and villages are in a county", wrong, 1)

    here = [area for area, is_inside in zip(areas, inside([area[2] for area in areas])) if is_inside]
    here = [name for level, name, _ in here if level in ("3", "4", "5", "6", "7")]
    all_names = set().union(*names.values())
    wrong = [name for name in here if normalised(name) not in all_names]
    checks.result("administrative areas of the extract are in the index", wrong, len(here))

    wrong = []
    for town, county in known["counties"]:
        hits = search.rows(f"{town} {county}", 0)
        if not any(row in search.places[town] and any(normalised(county) in names[area] for _, area in around(row))
                   for row in hits):  # fmt: skip
            wrong.append(f"{town}, {county}")
    checks.result("known towns are found with their county", wrong, len(known["counties"]))


def check_names(checks, search, streets):
    """
    Streets are found by the other names of each of their ways, and random streets and points of interest by their main
    name. All places were looked for already.
    """
    # ways that aren't in the index are outside of the region or have no main name
    names = sorted({(row, name) for way, name in streets if normaliser.words(name)
                    for (row,) in search.db.execute("select street from street_way where way = ?", (way,))})  # fmt: skip
    wrong = [f"{name} ({row})" for row, name in names if not search.rows(name, 1, f"and rowid = {row * 4 + 1}")]
    checks.result("streets are found by the other names of their ways", wrong, len(names))

    choice = random.Random(1)
    for kind, table in ((1, "street"), (2, "poi")):
        rows = search.db.execute(f"select id, name from {table} where name is not null order by id").fetchall()
        sample = choice.sample(rows, min(NAMES, len(rows)))
        wrong = [name for row, name in sample if normaliser.words(name)
                 and not search.rows(name, kind, f"and rowid = {row * 4 + kind}")]  # fmt: skip
        checks.result(f"random rows of the table {table} are found by their name", wrong, len(sample))


def check_addresses(checks, search, inside, known):
    """Random addresses: number, street and town are found, and the position has this address"""
    known = [entry for entry, is_inside in zip(known, inside([entry[3] for entry in known])) if is_inside]
    choice = random.Random(1)
    sample = choice.sample(known, min(ADDRESSES, len(known)))
    wrong = [f"{number}, {street}, {town}" for number, street, town, position, _ in sample
             if not search.address(number, street, town, position, KNOWN_ADDRESS)]  # fmt: skip
    enough(checks, "random addresses are found", wrong, len(sample))
    # the ones of buildings are somewhere in the building
    points = [entry for entry in known if entry[4]]
    sample = choice.sample(points, min(ADDRESSES, len(points)))
    wrong = [f"{number}, {street}, {town}" for number, street, town, position, _ in sample
             if (normalised(street), number) not in search.addresses_at(position)]  # fmt: skip
    enough(checks, "random positions have the right address", wrong, len(sample))


def enough(checks, name, wrong, total):
    if total and 1 - len(wrong) / total >= ENOUGH_ADDRESSES:
        for text in wrong:
            print(f"       not found, but that is allowed: {text}")
        print(f"ok     {name}: {total - len(wrong)} of {total}")
    else:
        checks.result(name, wrong or ["there are no addresses"], max(total, 1))


def check_known(checks, search, known):
    """Towns and addresses that somebody has written down"""
    wrong = []
    for name, lat, lng in known["towns"]:
        position = round(lat * 1e6), round(lng * 1e6)
        hits = search.rows(name, 0, limit=FIRST_HITS)
        if not any(i in search.places[name] and metres(search.positions[i], position) < KNOWN_TOWN for i in hits):
            wrong.append(name)
    checks.result("known towns are among the first hits", wrong, len(known["towns"]))
    wrong = [", ".join((number, street, town)) for number, street, town, lat, lng in known["addresses"]
             if not search.address(number, street, town, (round(lat * 1e6), round(lng * 1e6)),
                                   KNOWN_ADDRESS)]  # fmt: skip
    checks.result("known addresses are found", wrong, len(known["addresses"]))


def missing_places(search, known):
    """
    What known.json has and the index can't find. Each entry has a position in degrees, and most of them how many metres
    the result can be away from it. Names and texts can also have a tag behind that, like railway=station, so that the
    station itself has to be there and not only a street with its name.

    :return: {kind: (descriptions, how many entries there are)}
    """
    ret = {}

    def look(kind, what, found, near, metres_away=None):
        """:param found: the positions of what the index has"""
        wrong, total = ret.get(kind, ([], 0))
        best = min((metres(position, near) for position in found), default=None)
        if best is None or metres_away and best > metres_away:
            wrong.append(f"{what}: {'nothing' if best is None else f'the nearest is {best / 1000:.1f} km away'}")
        ret[kind] = wrong, total + 1

    def micro(lat, lng):
        return round(lat * 1e6), round(lng * 1e6)

    for number, street, town, lat, lng, limit in known.get("addresses", ()):
        near, found = micro(lat, lng), []
        for row in search.rows(f"{street} {town}", 1):
            name, houses = search.houses(row)
            if normalised(name) == normalised(street):
                found += [house[1] for house in houses if house[0].upper() == number.upper()]
        look("addresses", f"address {number} {street}, {town}", found, near, limit)
    for code, lat, lng, limit in known.get("postcodes", ()):
        found = search.db.execute("select lat, lng from postcode where code = ?", (code.replace(" ", ""),)).fetchall()
        look("postcodes", f"postcode {code}", found, micro(lat, lng), limit)
    # something with exactly this name, or with all words of the text
    entries = [(group, True, *entry) for group, entries in known["names"].items() for entry in entries]
    entries += [(group, False, *entry) for group, entries in known["texts"].items() for entry in entries]
    for group, is_name, text, lat, lng, limit, *tag in entries:
        found = []
        for kind, table in enumerate(("place", "street", "poi")):
            for row in search.rows(text, kind):
                own = "null" if table == "street" else f"(select tag from kind where kind.id = {table}.kind)"
                sql = f"select {own}, name, lat, lng from {table} where id = ?"
                own, name, *position = search.db.execute(sql, (row,)).fetchone()
                if tag and own != tag[0]:
                    continue
                others = search.db.execute("select name from name where object = ?", (row * 4 + kind,))
                names = [name, *(name for (others,) in others for name in others.split(";"))]
                if not is_name or any(normaliser.words(text) == normaliser.words(name) for name in names):
                    found.append(position)
        look(group, f"{group}: {text}", found, micro(lat, lng), limit)
    for town, lat, lng in known["positions"]:
        y, x = near = micro(lat, lng)
        reach_y = round(NEAR_STREET / 0.1112)
        reach_x = round(reach_y / math.cos(math.radians(lat)))
        # there is no table of cells for streets, so all are looked at. These are few questions.
        streets = search.db.execute(
            "select street.lat, street.lng, place.name, town.name from street join place on place.id = street.place "
            "left join place town on town.id = place.town where street.lat between ? and ? and street.lng between ? and ?",
            (y - reach_y, y + reach_y, x - reach_x, x + reach_x))  # fmt: skip
        nearest = min(streets, key=lambda street: metres(street[:2], near), default=(0, 0, "nothing", None))
        where = f"position {lat}, {lng}, it is in {nearest[3] or nearest[2]}"
        look("positions", where, [near] if town in nearest[2:] else [], near)
    return ret


def check_known_places(checks, search, known):
    """A few may be missing, but each of them is printed, because somebody should look for the reason"""
    result = missing_places(search, known)
    failed = []
    for kind, (wrong, total) in result.items():
        allowed = max(FEW_OF_KIND, int(KIND_MISSING * total))
        for text in wrong:
            print(f"       missing: {text}")
        print(f"       {kind}: {len(wrong)} of {total} are missing, {allowed} may be")
        if len(wrong) > allowed:
            failed.append(f"{len(wrong)} of {total} {kind}")
    count, total = (sum(numbers) for numbers in zip(*((len(wrong), total) for wrong, total in result.values())))
    allowed = max(FEW_MISSING, int(KNOWN_MISSING * total))
    print(f"       {count} of all {total} known places are missing, {allowed} may be")
    if count > allowed:
        failed.append(f"{count} of all {total}")
    # each kind counts as one, and all together as one more
    checks.result("enough of the known places of other sources are found", failed, len(result) + 1)


def tile_of(level, lat, lng):
    """The address of the tile with a position in degrees, and where in it, from 0 to 1"""
    x = (lng + 180) / 360 * 2**level
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**level
    return (level, int(x), int(y)), x % 1, y % 1


def is_in(feature, x, y):
    """Whether a point is in an area, that is inside of an odd number of its lines. The other lines are holes."""
    rings = [shapely.Polygon(ring) for ring in vector_tile.lines(feature) if len(ring) > 3]
    return sum(shapely.contains_xy(shapely.make_valid(ring), x, y) for ring in rings) % 2 == 1


def check_map(checks, search, archive, inside, places, region):
    """
    The labels are places of the index, and each type is at the levels that levels.txt promises

    :return: how much of each type there is
    """
    labels, found = [], counts.TileCounts()
    for entry in archive.entries:
        level = pmtiles.tile_zxy(entry.tile)[0]
        for feature in vector_tile.features(archive.tile(entry)):
            name = feature.tags.get("name")
            found.add(level, feature)
            if level == LEVELS[0] and feature.layer == "place" and name:
                x, y = vector_tile.lines(feature)[0][0]
                # the point of an area can also be in the tile next to it, which readers have to ignore
                if 0 <= x < feature.extent and 0 <= y < feature.extent:
                    labels.append((name, position_in(pmtiles.tile_zxy(entry.tile), x, y, feature.extent), feature.tags))
    check_languages(checks, labels, places, region)
    labels = [label for label, is_inside in zip(labels, inside([label[1] for label in labels])) if is_inside]
    wrong = [name for name, position, _ in labels
             if not any(metres(search.positions[i], position) < LABEL for i in search.places.get(name, ()))]  # fmt: skip
    checks.result("labels of the map are in the index", wrong, len(labels))

    wrong, promises = [], []
    for line in (PROFILE / "levels.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        kind, first, first_name = line.split()
        if kind.startswith("poly_"):
            continue  # areas can be too small for a level
        promises += [(kind, level, found.all, "") for level in LEVELS[1:] if level >= int(first)]
        if first_name != "-":
            promises += [(kind, level, found.named, "the names of ") for level in LEVELS[1:] if level >= int(first_name)]
    # lines can be too short for a lower level, so there have to be enough of them at the next higher one
    promises = [promise for promise in promises if promise[2][promise[0], promise[1] + 2] >= RARE]
    wrong = [f"{what}{kind} at level {level}" for kind, level, table, what in promises if not table[kind, level]]
    checks.result("types are at the levels that levels.txt promises", wrong, len(promises))
    return found


def check_languages(checks, labels, places, region):
    """The labels have the names in the languages of the region, if they differ from the one on site"""
    by_name = defaultdict(list)
    for name, position, tags in labels:
        by_name[name].append((position, tags))
    wrong, total = [], 0
    for kind, osm, tags, positions in places:
        if kind != "n":
            continue
        for position, shown in by_name.get(tags.get("name"), ()):
            if metres(position, positions[0]) > SAME_POINT:
                continue
            for key in region.shown_names:
                expected = tags.get(key) if tags.get(key) != tags["name"] else None
                total += expected is not None or key in shown
                if shown.get(key) != expected:
                    wrong.append(f"{tags['name']} has the {key} {shown.get(key)} instead of {expected}")
    checks.result("labels of the map have their names in the languages of the region", wrong, total)


def check_hours(checks, search, known):
    """Most opening hours are evaluated, and places whose hours are known from another source are open when they say so"""
    texts, values = (search.details(key) for key in ("opening_hours", "hours"))
    share = len(values) / max(len(texts), 1)
    wrong = [f"only {share:.1%}, at least {known['share']:.0%} have to be"] if share < known["share"] else []
    checks.result(f"opening hours are evaluated ({share:.1%})", wrong, 1)

    wrong, total = [], 0
    # [name, latitude, longitude, opening_hours of OpenStreetMap, {moment by the clock of the place: open or closed}]
    for name, lat, lng, text, moments in known["places"]:
        position = round(lat * 1e6), round(lng * 1e6)
        near = lambda rows: [v for n, p, v in rows if n == name and metres(p, position) < KNOWN_ADDRESS]  # noqa: E731
        # A shop can have other hours by now. Only the way from this text to its value is checked.
        if near(texts) != [text]:
            print(f"       {name} isn't checked, its opening hours in OpenStreetMap are {near(texts) or 'gone'} now")
            continue
        total += 1
        value = "".join(near(values))
        for moment, expected in moments.items():
            if not value or week.is_open(value, datetime.datetime.fromisoformat(moment)) != (expected == "open"):
                wrong.append(f"{name} isn't {expected} at {moment}: {text} became {value or 'nothing'}")
                break
    checks.result("known places are open at the right time", wrong, total)


def check_counts(checks, search, found, region, extract, downloads, result):
    """Nothing got lost since the extract, nor since an earlier build"""
    houses = sum(len(search.houses(street)[1]) for (street,) in search.db.execute("select street from house"))
    wrong, total = counts.compare_with_extract(
        found, search.db, houses, extract, LEVELS[0], region.postcode, has_networks(region.countries[0]))  # fmt: skip
    checks.result("common things of the extract are in the map", wrong, total)
    wrong, total = counts.compare_alerts(found, counts.of_alerts(extract), LEVELS[0])
    checks.result("what a driver is told about is in the map", wrong, total)

    sizes = {part: (downloads / name).stat().st_size for part, (name, _) in DOWNLOADS.items()}
    counts.write(result, found, counts.of_index(search.db), counts.of_points(search.db), sizes)
    earlier = region.folder / "counts.json"
    if not earlier.is_file():
        print(f"       there is no {earlier.name} of an earlier build, so nothing can be compared with it")
        return
    now, before = (json.loads(path.read_text(encoding="utf-8")) for path in (result, earlier))
    wrong, total = counts.compare_with_earlier(now, before, region.shown_names)
    checks.result("as much of everything as in the earlier build", wrong, total)
    if wrong:
        print(f"       If that is right, {result} has to replace regions/{region.id}/{earlier.name}")


def has_networks(country):
    """Whether there are rules for its road numbers"""
    lines = (PROFILE / "networks.txt").read_text(encoding="utf-8").splitlines()
    return any(line.startswith(f"{country} ") for line in lines)


def check_roads(checks, archive, tiles, known):
    """Known roads have their number and its network, from the first level with numbers on"""
    wrong, total = [], 0
    for name, lat, lng, number, network in known["places"]:  # [name, latitude, longitude, ref, network]
        for level in range(LEVELS[0], NUMBERS - 1, -2):
            total += 1
            tile = tile_of(level, lat, lng)[0]
            content = vector_tile.features(archive.tile(tiles[tile])) if tile in tiles else ()
            found = {pair for feature in content if feature.tags.get("ref")
                     for pair in zip(feature.tags["ref"].split(";"), feature.tags.get("network", "").split(";"))}  # fmt: skip
            here = {network for ref, network in found if ref == number}
            # a tile of a lower level can also have another part of the road, of another kind
            if network not in here or level == LEVELS[0] and len(here) > 1:
                wrong.append(f"{name}, level {level}: {here or 'no road'} instead of {network}")
    checks.result("known roads have the right kind of number", wrong, total)


def check_sea(checks, archive, tiles, known):
    # what has to be there, and what mustn't
    expected = {"sea": ("sea",), "land": (), "lakes": ("lake",)}
    wrong, total = [], 0
    for what, waters in expected.items():
        for name, lat, lng, lowest in known[what]:  # an island can be too small for the lower levels
            for level in range(LEVELS[0], lowest - 1, -2):
                total += 1
                tile, x, y = tile_of(level, lat, lng)
                content = vector_tile.features(archive.tile(tiles[tile])) if tile in tiles else ()
                here = {"sea" if feature.tags["type"] == "poly_water_tiled" else "lake" for feature in content
                        if feature.tags["type"].startswith("poly_water")
                        and is_in(feature, x * feature.extent, y * feature.extent)}  # fmt: skip
                if tile not in tiles or ("sea" in here) != ("sea" in waters) or not here.issuperset(waters):
                    wrong.append(f"no {what} at {name}, level {level}")
    checks.result("sea, land and lakes are where they should be", wrong, total)


def check_borders(checks, archive, tiles, borders):
    """
    The borders of countries and states are on the map. Tilemaker says nothing about relations with type=multipolygon, so
    if somebody has mapped a country as one of them, its border would be missing.
    """
    header = archive.header
    here = [(kind, way, lat / 1e6, lng / 1e6) for kind, way, (lat, lng) in borders
            if header.south < lat * 10 < header.north and header.west < lng * 10 < header.east]  # fmt: skip
    wrong, sample = [], random.Random(1).sample(here, min(BORDERS, len(here)))
    for kind, way, lat, lng in sample:
        tile, x, y = tile_of(LEVELS[0], lat, lng)
        content = vector_tile.features(archive.tile(tiles[tile])) if tile in tiles else ()
        if not any(shapely.LineString(line).distance(shapely.Point(x * feature.extent, y * feature.extent)) < ON_A_LINE
                   for feature in content if feature.tags["type"] == kind
                   for line in vector_tile.lines(feature)):  # fmt: skip
            wrong.append(f"no {kind} at the way {way}, {lat:.5f}, {lng:.5f}")
    checks.result("borders of countries and states are on the map", wrong, len(sample))


def check_lost_areas(checks, extract, archive, outline):
    """The areas of random tiles in the region have the shapes that they have in the extract"""
    found, pieces, tiles = lost_areas.differences(extract, archive, AREA_TILES, outline)
    wrong = [f"{kind} at {lat / 1e6:.5f}, {lng / 1e6:.5f}: {what}, {size / lost_areas.EXTENT**2:.2%} of a tile"
             for size, what, kind, (lat, lng) in found]  # fmt: skip
    name = f"areas are in {tiles} random tiles as in the extract"
    if len(wrong) > STRANGE_AREAS + pieces // PIECES_PER_STRANGE_AREA:
        checks.result(name, wrong, pieces)
        return
    checks.result(name, [], pieces)
    for text in wrong:
        print(f"       different, but so few are allowed: {text}")


def ask_valhalla(path, requests):
    """Valhalla opens the file like Navit does"""
    settings = json.loads(valhalla_program("settings", stdout=subprocess.PIPE).stdout)
    settings["mjolnir"] |= {"tile_extract": str(path.resolve()), "tile_dir": ""}
    settings["logging"]["type"] = ""
    with tempfile.NamedTemporaryFile("w", suffix=".json") as file:
        json.dump(settings, file)
        file.flush()
        text = "\n".join(map(json.dumps, requests))
        answers = valhalla_program("ask", file.name, input=text, stdout=subprocess.PIPE).stdout.splitlines()
    return [json.loads(answer) for answer in answers]


def points_of(line):
    """The points of a line in the text format of Valhalla, with six digits"""
    ret, lat, lng, values, value, shift = [], 0, 0, [], 0, 0
    for char in line.encode():
        value |= (char - 63 & 31) << shift
        shift += 5
        if char - 63 < 32:
            values.append(~(value >> 1) if value & 1 else value >> 1)
            value = shift = 0
    for i in range(0, len(values), 2):
        lat += values[i]
        lng += values[i + 1]
        ret.append({"lat": lat / 1e6, "lon": lng / 1e6})
    return ret


def check_routes(checks, path, region, known):
    """The roads are connected, and they know the side to drive on and the time zone"""
    names, lengths = [route[0] for route in known["routes"]], [route[5] for route in known["routes"]]
    minutes = [route[6] if len(route) > 6 else None for route in known["routes"]]
    answers = ask_valhalla(path, [
        {"action": "route", "costing": "auto", "units": "kilometers",
         "locations": [{"lat": a, "lon": b}, {"lat": c, "lon": d}]}
        for _, a, b, c, d, *_ in known["routes"]])  # fmt: skip
    wrong, slow, junctions = [], [], []
    for name, expected, usual, answer in zip(names, lengths, minutes, answers):
        trip = answer.get("trip")
        length = trip["summary"]["length"] if trip else 0
        if not 0.88 * expected <= length <= 1.12 * expected:
            wrong.append(f"{name}: {length:.0f} instead of {expected} km {answer.get('error', '')}")
        time = trip["summary"]["time"] / 60 if trip else 0
        if usual and not DRIVING_TIME[0] * usual <= time <= DRIVING_TIME[1] * usual:
            slow.append(f"{name}: {time:.0f} instead of {usual} minutes")
        if trip:
            line = points_of(trip["legs"][0]["shape"])
            turns = [line[turn["begin_shape_index"]] for turn in trip["legs"][0]["maneuvers"][1:-1]]
            junctions.append((name, turns[:: len(turns) // 5 + 1]))
    checks.result("known routes have the right length", wrong, len(names))
    checks.result("known routes take the right time", slow, sum(time is not None for time in minutes))

    wrong = []
    answers = ask_valhalla(path, [
        {"action": "locate", "costing": "auto", "verbose": True, "locations": turns} for _, turns in junctions
    ])  # fmt: skip
    for (name, _), answer in zip(junctions, answers):
        nodes = sum((place["nodes"] or [] for place in answer), []) if isinstance(answer, list) else []
        for node in nodes:
            land = node["administrative"]
            if (land["iso_3166-1"] not in region.countries or land["time_zone_name"] not in region.routing_timezones
                    or node["drive_on_right"] != (region.drives_on == "right")):  # fmt: skip
                wrong.append(f"{name}: {land}, drive on right: {node['drive_on_right']}")
                break
        if not nodes:
            wrong.append(f"{name}: no junctions")
    checks.result("roads know the side to drive on and their time zone", wrong, len(junctions))


def check_limits(checks, path, known):
    """Speed limits are in miles per hour or in kilometres per hour, and some roads have none, not an unknown one"""
    points = known.get("limits", ())  # [name, latitude, longitude, limit as in OpenStreetMap]
    if not points:
        return
    locations = [{"lat": lat, "lon": lng} for _, lat, lng, _ in points]
    [answer] = ask_valhalla(path, [{"action": "locate", "costing": "auto", "verbose": True, "locations": locations}])
    if not isinstance(answer, list):
        raise SystemExit(f"Valhalla can't find the roads with known speed limits: {answer['error']}")
    wrong = []
    for (name, _, _, limit), place in zip(points, answer):
        number, *unit = limit.split()
        expected = "unlimited" if limit == "none" else round(int(number) * (1.609344 if unit == ["mph"] else 1))
        found = {edge["edge_info"]["speed_limit"] for edge in place["edges"] or ()}
        if found != {expected}:
            wrong.append(f"{name}: {found or 'no road'} instead of {expected}")
    checks.result("roads have the right speed limit", wrong, len(points))


def check_sizes(checks, downloads, extract, known):
    load = sum((downloads / name).stat().st_size for name, _ in DOWNLOADS.values()) / 1e6
    limits = {}
    if "bin_bytes" in known:
        limits["1.5 times the .bin of the same region"] = 1.5 * known["bin_bytes"] / 1e6
    name = f"{EXTRACT_FACTOR} times the extract and {FIXED_SIZE / 1e6:g} MB"
    limits[name] = (EXTRACT_FACTOR * extract.stat().st_size + FIXED_SIZE) / 1e6
    # the first one counts, both are shown
    for name, limit in limits.items():
        print(f"       the download has {load:.1f} MB, {name} are {limit:.1f} MB")
    name, limit = next(iter(limits.items()))
    checks.result("the download isn't too large", [f"more than {name}"] if load > limit else [], 1)


def main(region_id, extract, package, downloads, result):
    region, extract, package, downloads = regions.find(region_id), Path(extract), Path(package), Path(downloads)
    known = region.checks()
    outline = region.outline()
    shapely.prepare(outline)

    def inside(positions):
        points = numpy.array(positions, dtype=float).reshape(-1, 2) / 1e6
        return shapely.contains_xy(outline, points[:, 1], points[:, 0])

    checks = Checks()
    search = Search(package / PARTS["search"])
    places, addresses, areas, streets, borders = read_text(extract, [*region.shown_names, *SEARCH_NAMES])
    check_places(checks, search, region, inside, places)
    check_towns(checks, search)
    check_areas(checks, search, region, inside, areas, known)
    check_names(checks, search, streets)
    check_addresses(checks, search, inside, addresses)
    check_known(checks, search, known)
    check_known_places(checks, search, region.known())
    archive = pmtiles.Archive(package / PARTS["tiles"])
    found = check_map(checks, search, archive, inside, places, region)
    check_hours(checks, search, known["hours"])
    check_counts(checks, search, found, region, extract, downloads, Path(result))
    tiles = {pmtiles.tile_zxy(entry.tile + i): entry for entry in archive.entries for i in range(entry.run)}
    check_roads(checks, archive, tiles, known["roads"])
    check_sea(checks, archive, tiles, known)
    check_borders(checks, archive, tiles, borders)
    check_lost_areas(checks, extract, archive, outline)
    check_routes(checks, package / PARTS["routing"], region, known)
    check_limits(checks, package / PARTS["routing"], known)
    check_sizes(checks, downloads, extract, known)
    if checks.failed:
        raise SystemExit("These checks have failed: " + "; ".join(checks.failed))


if __name__ == "__main__":
    main(*sys.argv[1:])
