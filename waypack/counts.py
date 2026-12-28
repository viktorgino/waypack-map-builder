"""How much of everything is in a package, to notice when a whole kind of things got lost.

It is compared with two other things:
- with the extract. That also works for a region that is built for the first time, but only for common things.
- with an earlier build of the region that was good, in regions/<id>/counts.json. Each build writes such a file.
"""

import json
import re
import subprocess
from collections import Counter

from waypack import opl

ENOUGH = 0.7  # of what the extract has. Some of it is outside of the region, twice there, or not good enough.
FEWER, LARGER = 0.8, 1.2  # than in the earlier build
FEW = 10  # so many can always be missing
COMMON = 20  # the index has hundreds of kinds of points of interest, and most of them only a few times
GONE = 3  # but if an attribute was there so often, some of it has to be left

# Tags that are common everywhere, and the types that they have in the tiles of the last level
IN_THE_TILES = {
    ("highway=motorway",): "highway_(land|city)",
    ("highway=trunk",): "street_n_lanes",
    ("highway=primary",): "street_4_(land|city)",
    ("highway=secondary",): "street_3_(land|city)",
    ("highway=tertiary",): "street_2_(land|city)",
    ("highway=residential", "highway=unclassified"): "street_1_(land|city)",
    ("highway=service",): "street_service|street_parking_lane|poly_service",
    ("highway=motorway_link", "highway=trunk_link", "highway=primary_link"): "ramp",
    ("highway=pedestrian",): "street_pedestrian|poly_pedestrian",
    ("highway=footway",): "footway.*",
    ("highway=cycleway",): "cycleway",
    ("highway=track",): "track_.*",
    ("highway=bus_stop",): "poi_bus_stop",
    ("railway=rail",): "rail",
    ("waterway=river",): "water_river",
    ("waterway=stream",): "water_stream",
    ("building",): "poly_building",
    ("natural=water",): "poly_water",
    ("natural=wood", "landuse=forest"): "poly_wood",
    ("landuse=farmland",): "poly_farm",
    ("landuse=residential",): "poly_town",
    ("place=village", "place=town", "place=city"): "town_label.*",
    ("amenity=parking",): "poi_car_parking",
    ("addr:housenumber",): "house_number",
}
# Tags that become an attribute, with the layer that has it
ATTRIBUTES = {
    ("lanes",): "street.lanes",
    ("maxspeed",): "street.maxspeed",
    ("oneway=yes",): "street.oneway",
    ("building:levels",): "building.levels",
}
# Nearly all of these roads have a number, and in countries with rules for them each number has a network
NUMBERED = ("highway=motorway", "highway=trunk", "highway=primary", "highway=secondary")
# The same for the points of interest of the index
IN_THE_INDEX = ("amenity=pub", "amenity=school", "amenity=place_of_worship", "amenity=fuel", "amenity=parking",
                "shop=supermarket", "tourism=hotel")  # fmt: skip
# For alerts there are only a few of most things, and they come from several objects. So their tags are counted in a simpler
# way than alerts.py does it, and this is the least part of them that has to be in the tiles.
OF_ALERTS = {
    "poi.barrier": 0.7,
    "poi.maxspeed": 0.7,
    "poi.enforcement": 0.7,
    "poi.direction": 0.5,  # some relations are for both directions, or not clear
    "street.hazard": 0.7,
    "street.hours": 0.7,
    "line.service": 0.7,
    "line.tram": 0.7,
}
TABLES = ("area", "place", "street", "street_way", "house", "house_cell", "postcode", "poi", "detail", "name")
# Details that index.py has calculated, and the ones of them that count once more
CALCULATED = {"opening_hours": "*", "hours": "*", "hours that may differ": "*!", "plugs": "*", "plugs with a power": "*:*"}


class TileCounts:
    """Features by (type, level): all of them, and the ones with a name. The other attributes by (layer.name, level)."""

    def __init__(self):
        self.all, self.named, self.attributes = Counter(), Counter(), Counter()

    def add(self, level, feature):
        key = feature.tags["type"], level
        self.all[key] += 1
        self.named[key] += feature.tags.get("name") is not None
        for name in feature.tags:
            if name not in ("type", "name"):
                self.attributes[f"{feature.layer}.{name}", level] += 1

    def of(self, table, types, level):
        return sum(count for (kind, at), count in table.items() if at == level and re.fullmatch(types, kind))


def of_index(db):
    ret = {table: db.execute(f"select count(*) from {table}").fetchone()[0] for table in TABLES}
    query = ("select count(*) from detail join meta on meta.key = 'detail.' || detail.key "
             "where meta.value = ? and detail.value glob ?")  # fmt: skip
    for name, form in CALCULATED.items():
        ret[name] = db.execute(query, (name.split(" ")[0], form)).fetchone()[0]
    return ret


def of_points(db):
    """How many points of interest each tag has, without the rare ones"""
    query = ("select tag, count(*) as number from poi join kind on kind.id = poi.kind group by tag having number >= ? "
             "order by tag")  # fmt: skip
    return dict(db.execute(query, (COMMON,)).fetchall())


def of_extract(extract):
    """How often each tag of the lists above is there, and the different postcodes"""
    tags = {tag for entry in (*IN_THE_TILES, *ATTRIBUTES) for tag in entry} | set(IN_THE_INDEX) | {"opening_hours"}
    command = ["osmium", "tags-count", "--no-progress", extract, *sorted(tags), "addr:postcode=*"]
    ret, postcodes = Counter(), set()
    for line in subprocess.run(command, stdout=subprocess.PIPE, encoding="utf-8", check=True).stdout.splitlines():
        count, *tag = [part.strip('"') for part in line.split("\t")]
        if tag[0] == "addr:postcode":
            postcodes.add(tag[1].replace(" ", "").upper())
        else:
            ret["=".join(tag)] = int(count)
    return ret, postcodes


def of_alerts(extract):
    """How many objects of the extract should have the attributes for alerts, by the names of OF_ALERTS"""
    ret, trams, crossings = Counter(), set(), set()
    filters = ("n/railway=level_crossing,tram_stop,tram_crossing,tram_level_crossing", "n/highway=speed_camera",
               "w/hazard=school_zone", "w/maxspeed:variable=school_zone", "w/maxspeed:conditional", "w/railway",
               "r/type=enforcement")  # fmt: skip
    for kind, osm, tags, fields in opl.objects(extract, *filters, alone=True):
        railway = tags.get("railway", "")
        if kind == "n":
            if tags.get("highway") == "speed_camera":
                ret["poi.maxspeed"] += re.fullmatch(r"\d+ mph|\d+ km/h", tags.get("maxspeed", "")) is not None
                ret["poi.enforcement"] += "average_speed" in (tags.get("enforcement"), tags.get("speed_camera"))
            elif railway == "level_crossing":
                ret["poi.barrier"] += "crossing:barrier" in tags
                crossings.add(osm)
            else:
                trams.add(osm)
        elif kind == "r":
            roles = [role for _, _, role in opl.members_of(fields)]
            ret["poi.direction"] += tags.get("enforcement") == "maxspeed" and roles.count("from") == roles.count("to") == 1
        elif "highway" in tags:
            is_zone = "school_zone" in (tags.get("hazard"), tags.get("maxspeed:variable"))
            condition = tags.get("maxspeed:conditional", "")
            ret["street.hazard"] += is_zone or "flashing" in condition
            ret["street.hours"] += is_zone and re.search(r"\(Mo-Fr \d\d:\d\d-", condition) is not None
        if kind == "w" and railway in ("rail", "light_rail"):
            ret["line.service"] += tags.get("service") in ("yard", "siding")
            if railway == "light_rail":
                # a railway that is a tram only in a town has more level crossings
                nodes = set(opl.nodes_of(fields))
                ret["line.tram"] += bool(nodes & trams) - bool(nodes & crossings)
    return ret


def compare_alerts(tiles, expected, last_level):
    """:return: what is missing, and how many things were compared"""
    wrong = []
    for name, part in OF_ALERTS.items():
        count = tiles.attributes[name, last_level]
        # most regions have so few of them that only the last one is noticed
        if count < part * expected[name] - FEW or count == 0 and expected[name] >= GONE:
            wrong.append(f"{name}: {count} of {expected[name]}")
    return wrong, len(OF_ALERTS)


def compare_with_extract(tiles, db, houses, extract, last_level, postcode, has_networks):
    """
    :param has_networks: whether there are rules for the road numbers of the country
    :return: what is missing, and how many things were compared
    """
    found, postcodes = of_extract(extract)
    kinds = Counter()
    for tag, count in db.execute("select tag, count(*) from poi join kind on kind.id = poi.kind group by tag"):
        kinds[tag] += count
    pairs = [(" and ".join(tags) + " in the tiles", tiles.of(tiles.all, types, last_level), sum(found[t] for t in tags))
             for tags, types in IN_THE_TILES.items()]  # fmt: skip
    pairs += [(f"{name} in the tiles", tiles.attributes[name, last_level], sum(found[t] for t in tags))
              for tags, name in ATTRIBUTES.items()]  # fmt: skip
    if has_networks:
        pairs.append(("street.network in the tiles", tiles.attributes["street.network", last_level],
                      sum(found[tag] for tag in NUMBERED)))  # fmt: skip
    pairs += [(f"{tag} in the index", kinds[tag], found[tag]) for tag in IN_THE_INDEX]
    pairs += [
        ("house numbers in the index", houses, found["addr:housenumber"]),
        ("postcodes in the index", db.execute("select count(*) from postcode").fetchone()[0],
         sum(re.fullmatch(postcode, code) is not None for code in postcodes)),
        ("opening hours in the index", db.execute(
            "select count(*) from detail join meta on meta.key = 'detail.' || detail.key where meta.value = ?",
            ("opening_hours",)).fetchone()[0], found["opening_hours"]),
        # nearly all of these have a name, and there are other streets with one
        ("ways of streets in the index", db.execute("select count(*) from street_way").fetchone()[0],
         found["highway=residential"]),
        # the index knows which ways have a name
        ("streets with a name in the tiles", tiles.of(tiles.named, "highway_.*|street_.*", last_level),
         db.execute("select count(*) from street_way").fetchone()[0]),
    ]  # fmt: skip
    wrong = [f"{name}: {count} of {expected}" for name, count, expected in pairs if count < ENOUGH * expected - FEW]
    return wrong, len(pairs)


def write(path, tiles, index, points, sizes):
    """A line for each attribute: {level: count}, and for each type: {level: [count, with a name]}"""
    types = {}
    for (kind, level), count in sorted(tiles.all.items()):
        types.setdefault(kind, {})[str(level)] = [count, tiles.named[kind, level]]
    attributes = {}
    for (name, level), count in sorted(tiles.attributes.items()):
        attributes.setdefault(name, {})[str(level)] = count
    attributes, types = (",\n".join(f"  {json.dumps(name)}: {json.dumps(levels)}" for name, levels in table.items())
                         for table in (attributes, types))  # fmt: skip
    text = (f'{{\n "download_bytes": {json.dumps(sizes)},\n "index": {json.dumps(index)},\n'
            f' "points of interest": {json.dumps(points)},\n "attributes": {{\n{attributes}\n }},\n "tiles": {{\n{types}\n }}\n}}\n')  # fmt: skip
    path.write_text(text, encoding="utf-8", newline="\n")


def of_other_languages(attributes, names):
    """How many names of towns there are in languages that nobody in the region speaks"""
    return sum(max(levels.values()) for name, levels in attributes.items()
               if name.startswith("place.name:") and name.removeprefix("place.") not in names)  # fmt: skip


def compare_with_earlier(now, earlier, shown_names):
    """
    Both are what write() has written.

    :param shown_names: the tags with names in the languages of the region
    :return: what is wrong, and how many numbers were compared
    """
    wrong, total = [], 0

    def compare(name, count, before):
        nonlocal total
        total += 1
        if count < FEWER * before - FEW:
            wrong.append(f"{name}: {count} instead of {before}")

    for table, before in earlier["index"].items():
        compare(f"{table} in the index", now["index"].get(table, 0), before)
    # the first counts were written without the points and the attributes
    for tag, before in earlier.get("points of interest", {}).items():
        compare(f"{tag} in the index", now["points of interest"].get(tag, 0), before)
    attributes = earlier.get("attributes", {})
    for name, levels in attributes.items():
        for level, before in levels.items():
            compare(f"{name} at level {level}", now["attributes"].get(name, {}).get(level, 0), before)
        # Few buildings have a min_height, and few towns a name in Thai. Of the names all languages count together,
        # because the only ones in one language can really be deleted by a mapper.
        if not name.startswith("place.name:"):
            total += 1
            if name not in now["attributes"] and max(levels.values()) >= GONE:
                wrong.append(f"{name} is gone, there were {max(levels.values())}")
    if attributes:
        count, before = (of_other_languages(table, shown_names) for table in (now["attributes"], attributes))
        compare("names of towns in other languages", count, before)
    for kind, levels in earlier["tiles"].items():
        for level, (before, named) in levels.items():
            count = now["tiles"].get(kind, {}).get(level, (0, 0))
            compare(f"{kind} at level {level}", count[0], before)
            compare(f"names of {kind} at level {level}", count[1], named)
    for part, before in earlier["download_bytes"].items():
        total += 1
        if now["download_bytes"][part] > LARGER * before:
            wrong.append(f"the download of {part} has {now['download_bytes'][part]} bytes, before it had {before}")
    return wrong, total
