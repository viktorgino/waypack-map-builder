"""Checks whether everything is in a package that has to be there, chapter 5 ("Every town has to be found") and others.

    python3 -m waypack.check_content <region id> <extract.osm.pbf> <package folder> <download folder>

What is known about the region is in regions/<id>/checks.json, which should come from other sources than OpenStreetMap.
All checks are run, and any that fails stops the build.
"""

import json
import math
import random
import re
import subprocess
import sys
import tempfile
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path

import numpy
import shapely

from waypack import house_list, normaliser, pmtiles, regions, vector_tile
from waypack.check_package import open_search
from waypack.normaliser import normalised
from waypack.package import DOWNLOADS, PARTS
from waypack.projection import metres
from waypack.routing import valhalla_program
from waypack.tiles import LEVELS, PROFILE

ADDRESSES, ENOUGH_ADDRESSES = 1000, 0.99
NEAR_HOUSE = 15  # metres, from a position to the house number that is its address
KNOWN_TOWN = 3000  # metres, the middle of a large town isn't the same for everybody
KNOWN_ADDRESS = 300
LABEL = 200
FIRST_HITS = 10
RARE = 20  # so few lines of a type can all be too short for the next level


class Checks:
    def __init__(self):
        self.failed = []

    def result(self, name, wrong, total):
        """:param wrong: descriptions of what is wrong"""
        print(f"{'failed' if wrong else 'ok':6} {name}: {total - len(wrong)} of {total}")
        for text in wrong[:20]:
            print(f"       {text}")
        if wrong:
            self.failed.append(name)


class Search:
    """Asks the index in the way of Navit"""

    def __init__(self, path):
        self.db = open_search(path)
        self.places = defaultdict(list)  # by name: positions
        for object, name in self.db.execute("select id * 4, name from place union select object, name from name "
                                            "where object & 3 = 0 and lang not in ('ref')"):  # fmt: skip
            self.places[name].append(object >> 2)
        self.positions = {i: (lat, lng) for i, lat, lng in self.db.execute("select id, lat, lng from place")}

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
            found += [(metres(house[1], position), normalised(name), house[0]) for house in houses]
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


def read_text(extract):
    """
    Reads an extract by another way than extract.py, with the program osmium and its format OPL

    :return: the places as (kind, id, tags, positions), and the complete addresses as (number, street, town, one
             position, whether it is a node)
    """
    unescape = lambda text: re.sub("%([0-9a-f]+)%", lambda m: chr(int(m[1], 16)), text)  # noqa: E731
    nodes, ways, places, addresses = Nodes(), {}, [], []
    command = ["osmium", "tags-filter", "--no-progress", "-f", "opl,add_metadata=false", "-o", "-", extract,
               "nwr/place", "nwr/addr:housenumber"]  # fmt: skip
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8") as process:
        for text in process.stdout:
            kind, osm, tags, members = text[0], int(text[1 : text.index(" ")]), {}, []
            fields = {field[0]: field[1:] for field in text.rstrip("\n").split(" ")[1:] if field}
            if fields.get("T"):
                tags = dict(map(unescape, tag.split("=", 1)) for tag in fields["T"].split(","))
            if kind == "n" and fields.get("x"):
                nodes.add(osm, round(float(fields["y"]) * 1e6), round(float(fields["x"]) * 1e6))
                members = [osm]
            elif kind == "w":
                members = array("q", [int(node[1:]) for node in fields.get("N", "").split(",") if node])
                ways[osm] = members
            elif kind == "r":
                for member in filter(None, fields.get("M", "").split(",")):
                    ref = int(member[1 : member.index("@")])
                    if member[0] == "w" and ref not in ways:
                        members = []  # it is cut off by the extract
                        break
                    members += [ref] if member[0] == "n" else ways[ref] if member[0] == "w" else []
            if tags.get("place"):
                places.append((kind, osm, tags, nodes.get(members)))
            number, street, town = (tags.get("addr:" + key, "").strip() for key in ("housenumber", "street", "city"))
            if number and street and town:
                addresses += [(number, street, town, position, kind == "n") for position in nodes.get(members[:1])]
    if process.returncode != 0:
        raise SystemExit("osmium can't read the extract")
    return places, addresses


def check_places(checks, search, region, inside, places):
    """1. each place of the extract is there, 2. it is found by each of its names"""
    keys = ["name", *region.shown_names]
    numbers = {osm for (osm,) in search.db.execute("select osm from place")}
    wrong, total = [], 0
    for kind, osm, tags, positions in places:
        names = [tags[key] for key in keys if tags.get(key)]
        if tags.get("place", "no") in ("no", "yes") or not names or not positions or not inside(positions).all():
            continue
        total += 1
        if osm * 4 + "nwr".index(kind) in numbers:
            continue
        same = [search.positions[i] for i in search.places.get(names[0], ())]
        if not any(metres(position, positions[0]) < 5000 + spread(positions) for position in same):
            wrong.append(f"{kind}{osm} {names[0]}")
    checks.result("places of the extract are in the index", wrong, total)

    wrong, total = [], 0
    for name, rows in search.places.items():
        for row in rows:
            total += 1
            if not search.rows(name, 0, f"and rowid = {row * 4}"):
                wrong.append(f"{name} ({row})")
    checks.result("places are found by all of their names", wrong, total)


def spread(positions):
    lat, lng = [p[0] for p in positions], [p[1] for p in positions]
    return metres((min(lat), min(lng)), (max(lat), max(lng)))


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


def position_in(tile, x, y, extent):
    """A point of a tile in millionths of a degree"""
    z, column, line = tile
    lng = (column + x / extent) / 2**z * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (line + y / extent) / 2**z))))
    return round(lat * 1e6), round(lng * 1e6)


def tile_of(level, lat, lng):
    """The address of the tile with a position in degrees, and where in it, from 0 to 1"""
    x = (lng + 180) / 360 * 2**level
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2**level
    return (level, int(x), int(y)), x % 1, y % 1


def area_of(feature):
    """An area with its holes. A point is in it if it is in an odd number of its lines."""
    ret = shapely.Polygon()
    for ring in vector_tile.lines(feature):
        if len(ring) > 3:
            ret = shapely.symmetric_difference(ret, shapely.make_valid(shapely.Polygon(ring)))
    return ret


def check_map(checks, search, archive, inside):
    """The labels are places of the index, and each type is at the levels that levels.txt promises"""
    labels, count, named = [], Counter(), Counter()
    for entry in archive.entries:
        level = pmtiles.tile_zxy(entry.tile)[0]
        for feature in vector_tile.features(archive.tile(entry)):
            kind, name = feature.tags["type"], feature.tags.get("name")
            # areas can be too small
            if feature.kind != vector_tile.AREA:
                count[kind, level] += 1
                named[kind, level] += name is not None
            if level == LEVELS[0] and feature.layer == "place" and name:
                x, y = vector_tile.lines(feature)[0][0]
                # the point of an area can also be in the tile next to it, which readers have to ignore
                if 0 <= x < feature.extent and 0 <= y < feature.extent:
                    labels.append((name, position_in(pmtiles.tile_zxy(entry.tile), x, y, feature.extent)))
    labels = [label for label, is_inside in zip(labels, inside([label[1] for label in labels])) if is_inside]
    wrong = [name for name, position in labels
             if not any(metres(search.positions[i], position) < LABEL for i in search.places.get(name, ()))]  # fmt: skip
    checks.result("labels of the map are in the index", wrong, len(labels))

    wrong, promises = [], []
    for line in (PROFILE / "levels.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        kind, first, first_name = line.split()
        promises += [(kind, level, count, "") for level in LEVELS[1:] if level >= int(first)]
        if first_name != "-":
            promises += [(kind, level, named, "the names of ") for level in LEVELS[1:] if level >= int(first_name)]
    # lines can be too short for a lower level, so there have to be enough of them at the next higher one
    promises = [promise for promise in promises if promise[2][promise[0], promise[1] + 2] >= RARE]
    wrong = [f"{what}{kind} at level {level}" for kind, level, table, what in promises if not table[kind, level]]
    checks.result("types are at the levels that levels.txt promises", wrong, len(promises))


def check_sea(checks, archive, known):
    tiles = {}
    for entry in archive.entries:
        for i in range(entry.run):
            tiles[pmtiles.tile_zxy(entry.tile + i)] = entry
    wrong, total = [], 0
    for what in ("sea", "land"):
        for name, lat, lng, lowest in known[what]:  # an island can be too small for the lower levels
            for level in range(LEVELS[0], lowest - 1, -2):
                total += 1
                tile, x, y = tile_of(level, lat, lng)
                content = vector_tile.features(archive.tile(tiles[tile])) if tile in tiles else ()
                is_sea = any(shapely.contains_xy(area_of(feature), x * feature.extent, y * feature.extent)
                             for feature in content if feature.tags["type"] == "poly_water_tiled")  # fmt: skip
                if is_sea != (what == "sea") or tile not in tiles:
                    wrong.append(f"no {what} at {name}, level {level}")
    checks.result("sea and land are where they should be", wrong, total)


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
    answers = ask_valhalla(path, [
        {"action": "route", "costing": "auto", "units": "kilometers",
         "locations": [{"lat": a, "lon": b}, {"lat": c, "lon": d}]}
        for _, a, b, c, d, _ in known["routes"]])  # fmt: skip
    wrong, junctions = [], []
    for name, expected, answer in zip(names, lengths, answers):
        trip = answer.get("trip")
        length = trip["summary"]["length"] if trip else 0
        if not 0.88 * expected <= length <= 1.12 * expected:
            wrong.append(f"{name}: {length:.0f} instead of {expected} km {answer.get('error', '')}")
        if trip:
            line = points_of(trip["legs"][0]["shape"])
            turns = [line[turn["begin_shape_index"]] for turn in trip["legs"][0]["maneuvers"][1:-1]]
            junctions.append((name, turns[:: len(turns) // 5 + 1]))
    checks.result("known routes have the right length", wrong, len(names))

    wrong = []
    answers = ask_valhalla(path, [
        {"action": "locate", "costing": "auto", "verbose": True, "locations": turns} for _, turns in junctions
    ])  # fmt: skip
    for (name, _), answer in zip(junctions, answers):
        nodes = sum((place["nodes"] or [] for place in answer), []) if isinstance(answer, list) else []
        for node in nodes:
            land = node["administrative"]
            if (land["iso_3166-1"] not in region.countries or land["time_zone_name"] not in region.timezones
                    or node["drive_on_right"] != (region.drives_on == "right")):  # fmt: skip
                wrong.append(f"{name}: {land}, drive on right: {node['drive_on_right']}")
                break
        if not nodes:
            wrong.append(f"{name}: no junctions")
    checks.result("roads know the side to drive on and their time zone", wrong, len(junctions))


def check_sizes(checks, downloads, extract, known):
    load = sum((downloads / name).stat().st_size for name, _ in DOWNLOADS.values()) / 1e6
    limits = {}
    if "bin_bytes" in known:
        limits["1.5 times the .bin of the same region"] = 1.5 * known["bin_bytes"] / 1e6
    limits["1.15 times the extract"] = 1.15 * extract.stat().st_size / 1e6
    # one of them is enough: the .bin and the extract are of different days
    for name, limit in limits.items():
        print(f"       the download has {load:.0f} MB, {name} are {limit:.0f} MB")
    name, limit = next(iter(limits.items()))
    checks.result("the download isn't too large", [f"more than {name}"] if load > limit else [], 1)


def main(region_id, extract, package, downloads):
    region, extract, package = regions.find(region_id), Path(extract), Path(package)
    known = region.checks()
    outline = region.outline()
    shapely.prepare(outline)

    def inside(positions):
        points = numpy.array(positions, dtype=float).reshape(-1, 2) / 1e6
        return shapely.contains_xy(outline, points[:, 1], points[:, 0])

    checks = Checks()
    search = Search(package / PARTS["search"])
    places, addresses = read_text(extract)
    check_places(checks, search, region, inside, places)
    check_addresses(checks, search, inside, addresses)
    check_known(checks, search, known)
    archive = pmtiles.Archive(package / PARTS["tiles"])
    check_map(checks, search, archive, inside)
    check_sea(checks, archive, known)
    check_routes(checks, package / PARTS["routing"], region, known)
    check_sizes(checks, Path(downloads), extract, known)
    if checks.failed:
        raise SystemExit("These checks have failed: " + "; ".join(checks.failed))


if __name__ == "__main__":
    main(*sys.argv[1:])
