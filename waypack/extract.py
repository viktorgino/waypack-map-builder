"""Reads an extract of OpenStreetMap and keeps the objects that the search index is made of.

    python3 -m waypack.extract <extract.osm.pbf> <objects.pickle>

This program decides nothing, the rules are in index.py. It is a program of its own because of the licences: libosmium
has parts under the Apache License 2.0, which don't go together with code that is under version 2 of the GPL only.
That's why nothing of Navit or maptool may be copied into this file, and why it doesn't import other files. This
file is under version 2 of the GPL as well, with the additional permission to combine it with libosmium and protozero.

All positions are in millionths of a degree, latitude first.
"""

import pickle
import sys
from array import array
from collections import Counter
from pathlib import Path

import osmium
from osmium.osm import NODE, RELATION, WAY

POI_KEYS = ("amenity", "shop", "tourism", "leisure", "office", "historic", "railway", "aeroway", "healthcare", "sport",
            "natural", "craft", "emergency")  # fmt: skip
# index.py needs these as well to choose what something is
MORE_KEYS = ("religion", "cuisine", "ele", "station", "usage", "abandoned", "disused", "access")
DETAIL_KEYS = ("opening_hours", "website", "contact:website", "phone", "contact:phone", "fee", "wheelchair", "capacity",
               "operator", "brand", "cuisine",
               "network", "motorcar", "charge", "maxstay", "payment:contactless")  # fmt: skip
# all tags that begin with these
DETAIL_GROUPS = ("socket:", "fuel:")
ADDRESS_KEYS = ("addr:housenumber", "addr:postcode")
NAME_KEYS = {"name", "alt_name", "old_name", "short_name", "loc_name", "official_name", "int_name"}
# these are useful without a name and without an address
UNNAMED = {"fuel", "charging_station", "parking", "toilets"}
# relations that are one thing, unlike routes
OBJECT_TYPES = {"multipolygon", "boundary", "site"}
JUNCTION_ROADS = {"motorway", "trunk", "primary", "secondary"}
# landmarks.py chooses which of these are something to look for, with what is in LANDMARK_KEYS
LANDMARKS = {"highway": {"services", "rest_area"}, "man_made": {"bridge", "tunnel"}, "natural": {"coastline", "water"}}
LANDMARK_KEYS = ("highway", "man_made", "natural", "junction", "bridge:name", "tunnel:name", "railway", "water",
                 "waterway", "wikipedia", "place")  # fmt: skip


def same(text):
    """One object for all equal texts. Millions of addresses share their streets, towns and postcodes."""
    return sys.intern(text) if text else None


def names_of(tags):
    return {tag.k: tag.v for tag in tags if tag.k in NAME_KEYS or tag.k.startswith("name:")}


def number(text):
    return int(text) if text and text.isascii() and text.isdigit() else 0


def point(location):
    return round(location.lat * 1e6), round(location.lon * 1e6)


def line_of(way):
    """The points of a way as one list of numbers: latitude, longitude, latitude, ..."""
    ret = array("i")
    for node in way.nodes:
        if node.location.valid():
            ret.extend(point(node.location))
    return ret


def middle(line):
    """The average of the points of a building or another small area"""
    lat, lng = line[::2], line[1::2]
    return (round(sum(lat) / len(lat)), round(sum(lng) / len(lng))) if lat else None


def is_place(tags):
    # every kind of place, because the list of values isn't closed
    return tags.get("place") not in (None, "no", "yes")


def is_poi(tags, names):
    return any(tags.get(key) for key in POI_KEYS) and bool(
        names or tags.get("amenity") in UNNAMED or any(tags.get(key) for key in ADDRESS_KEYS)
    )


def poi_of(kind, osm, tags, names, position):
    return dict(
        kind=kind,
        osm=osm,
        names=names,
        tags={key: tags.get(key) for key in POI_KEYS + MORE_KEYS if tags.get(key)},
        position=position,
        details={key: tags.get(key) for key in DETAIL_KEYS if tags.get(key)}
        | {tag.k: tag.v for tag in tags if tag.k.startswith(DETAIL_GROUPS)},
        house=tags.get("addr:housenumber"),
        street=tags.get("addr:street"),
        city=tags.get("addr:city"),
        postcode=tags.get("addr:postcode"),
    )


def house_of(kind, osm, tags, position, street=None):
    """
    (kind, id, number, street, place without streets, city, postcode, position, street that the place is at)

    :param street: from a relation that has the house as a member
    """
    own = tags.get("addr:street") or tags.get("addr:substreet")
    place, city, postcode = (same(tags.get(f"addr:{key}")) for key in ("place", "city", "postcode"))
    # A court or an estate has numbers of its own, and this is only the street where one gets to it
    beside = tags.get("addr:parentstreet") or street
    if not own and not place:
        own = beside
    beside = None if own else beside
    return kind, osm, same(tags.get("addr:housenumber")), same(own), place, city, postcode, position, same(beside)


def place_of(kind, osm, tags, names, position):
    return dict(
        kind=kind,
        osm=osm,
        place=tags.get("place"),
        names=names,
        population=number(tags.get("population")),
        position=position,
        postcode=tags.get("postal_code"),
    )


def is_landmark(tags, names):
    named_part = tags.get("bridge:name") or tags.get("tunnel:name")
    junction = tags.get("junction") and not tags.get("highway")
    found = named_part or names and (junction or any(tags.get(key) in values for key, values in LANDMARKS.items()))
    return bool(found)


def landmark_of(kind, osm, tags, names, line):
    """:param line: of a way, or the position of a node as such a list"""
    return dict(kind=kind, osm=osm, names=names, line=line,
                tags={key: tags.get(key) for key in LANDMARK_KEYS if tags.get(key)})  # fmt: skip


def read_relations(path):
    """The relations that are something in the index, with their members, and the streets that houses are members of"""
    relations, members, streets = {}, {}, {}
    for o in osmium.FileProcessor(path, RELATION):
        tags, names = o.tags, names_of(o.tags)
        if tags.get("type") in ("associatedStreet", "street") and names.get("name"):
            houses = [member for member in o.members if member.role in ("house", "address")]
            streets.update({(member.type, member.ref): names["name"] for member in houses})
        is_object = tags.get("type") in OBJECT_TYPES
        own = [(member.type, member.ref, member.role) for member in o.members]
        if is_object:
            members[o.id] = own
        relation = dict(type=tags.get("type"), names=names, members=own)
        if is_place(tags) and names:
            relation["place"] = place_of("r", o.id, tags, names, None)
        if is_object and is_poi(tags, names):
            relation["poi"] = poi_of("r", o.id, tags, names, None)
        if is_object and any(tags.get(key) for key in ADDRESS_KEYS):
            relation["house"] = house_of("r", o.id, tags, None)
        if is_object and is_landmark(tags, names):
            relation["landmark"] = landmark_of("r", o.id, tags, names, None)
        elif tags.get("type") == "junction" and names:
            relation["landmark"] = landmark_of("r", o.id, tags, names, None)
            relation["landmark"]["tags"]["junction"] = "yes"
        if tags.get("boundary") == "administrative" and number(tags.get("admin_level")) and names:
            country = tags.get("ISO3166-1:alpha2") or tags.get("ISO3166-1")
            relation["admin"] = dict(level=number(tags.get("admin_level")), country=country)
        if len(relation) > 3:
            relations[o.id] = relation
    # A member that is a relation itself is replaced by its members, one step deep. Not if it is a district inside,
    # and the centre of a member isn't the centre of the whole.
    for relation in relations.values():
        flat = []
        for kind, ref, role in relation["members"]:
            if kind != "r":
                flat.append((kind, ref, role))
            elif role != "subarea":
                inside = [member for member in members.get(ref, ()) if member[0] != "r"]
                flat += [(k, r, x or role) for k, r, x in inside if x not in ("label", "admin_centre")]
        relation["members"] = flat
    return relations, streets


def read_objects(path, index, street_of):
    """The nodes and ways with tags"""
    places, streets, houses, pois, junctions = [], [], [], [], {}
    landmarks, tunnels, number_lines = [], [], []
    keys = POI_KEYS + ADDRESS_KEYS + ("place", "highway", "man_made", "junction", "bridge:name", "tunnel:name",
                                      "addr:interpolation")  # fmt: skip
    reader = osmium.FileProcessor(path, NODE | WAY).with_locations(index).with_filter(osmium.filter.KeyFilter(*keys))
    for o in reader:
        tags, names, kind = o.tags, names_of(o.tags), "n" if o.is_node() else "w"
        highway = tags.get("highway")
        if kind == "n":
            line, position = None, point(o.location)
        else:
            line = line_of(o)
            position = middle(line)
        if is_place(tags) and names:
            places.append(place_of(kind, o.id, tags, names, position))
        if position and is_landmark(tags, names):
            landmarks.append(landmark_of(kind, o.id, tags, names, line or array("i", position)))
        if kind == "w" and tags.get("addr:interpolation"):
            nodes = [(node.ref, *point(node.location)) for node in o.nodes if node.location.valid()]
            number_lines.append((o.id, tags.get("addr:interpolation"), tags.get("addr:street"), nodes))
        if kind == "n" and highway == "motorway_junction":
            junctions[o.id] = dict(names=names, ref=tags.get("ref"), position=position, roads=Counter())
        if kind == "w" and highway:
            ref = tags.get("ref")
            if line and tags.get("tunnel") == "yes":
                tunnels.append(line)
            if line and (names or ref):
                streets.append((o.id, names, ref, highway, line, tags.get("postal_code")))
            if ref and highway in JUNCTION_ROADS:
                for node in o.nodes:
                    if node.ref in junctions:
                        junctions[node.ref]["roads"][highway, ref] += 1
            continue
        if not position:
            continue
        if any(tags.get(key) for key in ADDRESS_KEYS):
            houses.append(house_of(kind, o.id, tags, position, street_of.get((kind, o.id))))
        if is_poi(tags, names):
            pois.append(poi_of(kind, o.id, tags, names, position))
    return dict(places=places, streets=streets, houses=houses, pois=pois, junctions=junctions, landmarks=landmarks,
                tunnels=tunnels, number_lines=number_lines)  # fmt: skip


def read_members(path, index, relations):
    """The lines and points of the relations: ways as (first node, last node, line, whether it is complete)"""
    wanted = {"n": set(), "w": set()}
    for relation in relations.values():
        for kind, ref, _ in relation["members"]:
            wanted[kind].add(ref)
    ways, nodes = {}, {}
    if wanted["w"]:
        reader = osmium.FileProcessor(path, NODE | WAY).with_locations(index)
        reader = reader.with_filter(osmium.filter.EntityFilter(WAY)).with_filter(osmium.filter.IdFilter(wanted["w"]))
        for o in reader:
            refs = [node.ref for node in o.nodes if node.location.valid()]
            if len(refs) > 1:
                ways[o.id] = refs[0], refs[-1], line_of(o), len(refs) == len(o.nodes)
    if wanted["n"]:
        for o in osmium.FileProcessor(path, NODE).with_filter(osmium.filter.IdFilter(wanted["n"])):
            nodes[o.id] = point(o.location)
    return ways, nodes


def main(path, result):
    # The positions of all nodes are in a file that the system can keep in memory or not. 16 bytes for each node.
    def index(name):
        file = Path(result).with_name(name)
        file.unlink(missing_ok=True)
        return file, f"sparse_file_array,{file}"

    relations, street_of = read_relations(path)
    file, storage = index("nodes-1.tmp")
    objects = read_objects(path, storage, street_of)
    file.unlink(missing_ok=True)
    file, storage = index("nodes-2.tmp")
    ways, nodes = read_members(path, storage, relations)
    file.unlink(missing_ok=True)
    time = osmium.io.Reader(path).header().get("osmosis_replication_timestamp", "")
    objects |= dict(relations=relations, ways=ways, nodes=nodes, time=time)
    for name in ("places", "streets", "houses", "pois", "junctions", "landmarks", "tunnels", "number_lines", "relations",
                 "ways", "nodes"):  # fmt: skip
        print(f"{len(objects[name])} {name}")
    with open(result, "wb") as file:
        pickle.dump(objects, file, protocol=pickle.HIGHEST_PROTOCOL)


if __name__ == "__main__":
    main(*sys.argv[1:])
