"""Things that people drive to although nothing has its address there: large bridges, tunnels, named crossroads, service
areas at motorways, lakes, and small islands that are only a line on the map

extract.py collects everything of these kinds with a name. Here is chosen what somebody would type, because each canal
has a bridge every few hundred metres, and all of them have names.
"""

import re
from collections import defaultdict

import numpy
import shapely

from waypack.normaliser import normalised
from waypack.projection import metres, project, project_line, scale, unproject
from waypack.shapes import inner_point, main_part

# metres from one end to the other. With an article in Wikipedia also smaller ones: the old bridge of a town.
LONG_BRIDGE = 50
LARGE_LAKE = 300
SAME_THING = 3000  # both carriageways of a bridge, or the parts of a lake, if they have the same name
SAME_POI = 1000  # between a bridge and a point of interest with its name
SAME_PLACE = 5000  # between a small island and another object for it
ISLAND = 1_000_000  # square metres. What is smaller is an islet, like everywhere in OpenStreetMap.
ROAD_IN_TUNNEL = 0.5  # of the length of an outline, so much of it has to have a road inside
NEAR_ROAD = 1000  # from the middle of a service area to its road
# The signs at the motorway say "Cardiff West services", and the map has the company in front of it
COMPANIES = re.compile("(?:Moto|Welcome Break|Road ?chef|Extra|Applegreen) (?=.* services$)", re.IGNORECASE)
FLOWING = {"river", "stream", "canal", "lock", "moat", "basin", "wastewater", "stream_pool", "ditch", "drain", "rapids",
           "fish_pass", "harbour", "fountain"}  # fmt: skip


def shape_of(landmark, shapes):
    """The line, area or point in the projection, or None"""
    if landmark["kind"] == "r":
        relation = landmark["relation"]
        if relation["type"] == "junction":  # its roads have no shape together
            position = shapes.position(relation)
            return shapely.points(project(position)) if position else None
        return shapes.area(relation)
    line = project_line(landmark["line"])
    if len(line) == 1:
        return shapely.points(line[0])
    if len(line) > 3 and (line[0] == line[-1]).all():
        return shapely.make_valid(shapely.polygons(line))
    return shapely.linestrings(line) if len(line) else None


def middle(shape):
    if shapely.get_dimensions(shape) == 2:
        return inner_point(main_part(shape))
    point = shapely.line_interpolate_point(shape, 0.5, normalized=True) if shapely.get_dimensions(shape) else shape
    return unproject(shapely.get_x(point), shapely.get_y(point))


def size(shape):
    """The diagonal of the box around it in metres"""
    west, south, east, north = shapely.bounds(shape)
    return metres(unproject(west, south), unproject(east, north))


def kinds_of(landmark, shape, has_road):
    """
    What it is: pairs (tag, names). A road can be on a bridge and have a name of its own.

    :param has_road: whether a road goes through an outline of a tunnel
    """
    tags, names = landmark["tags"], landmark["names"]
    # not wikidata: each listed bridge of a canal has an entry there
    large_enough = "wikipedia" in tags or size(shape) >= LONG_BRIDGE
    ret = []
    if tags.get("highway") in ("services", "rest_area"):
        ret.append((f"highway={tags['highway']}", names))
    elif tags.get("junction", "no") != "no" and "highway" not in tags:
        ret.append(("junction=yes", names))
    for part in ("bridge", "tunnel"):
        own = names if tags.get("man_made") == part else {}
        if f"{part}:name" in tags:
            own = {**{key: name for key, name in own.items() if key != "name"}, "name": tags[f"{part}:name"]}
        # nobody drives to a tunnel of a railway or a canal
        if own and large_enough and (part == "bridge" or "highway" in tags or has_road(shape)):
            ret.append((f"man_made={part}", own))
    # a dock has the tag waterway, too
    is_lake = tags.get("natural") == "water" and tags.get("water") not in FLOWING and "waterway" not in tags
    if is_lake and size(shape) >= LARGE_LAKE:
        ret.append(("natural=water", names))
    if tags.get("natural") == "coastline" and "place" not in tags and shapely.get_dimensions(shape) == 2:
        ret.append(("natural=coastline", names))
    return [(tag, names) for tag, names in ret if names.get("name")]


class Landmarks:
    def __init__(self, objects, shapes):
        """Reads all of them, joins the parts of the same thing, and adds the islands to the places"""
        found = defaultdict(list)  # by kind and name
        roads = numpy.array([shapely.linestrings(project_line(line)) for line in objects["tunnels"] if len(line) > 2])
        tree = shapely.STRtree(roads)

        def has_road(outline):
            if shapely.get_dimensions(outline) < 2:
                return False
            inside = shapely.intersection(roads[tree.query(outline, "intersects")], outline)
            return shapely.length(inside).sum() * scale(middle(outline)) >= ROAD_IN_TUNNEL * size(outline)

        relations = [relation["landmark"] | {"relation": relation} for relation in objects["relations"].values()
                     if "landmark" in relation]  # fmt: skip
        for landmark in objects["landmarks"] + relations:
            shape = shape_of(landmark, shapes)
            if shape is None or shapely.is_empty(shape):
                continue
            for tag, names in kinds_of(landmark, shape, has_road):
                # several names are possible: the first one is the main one
                first, *others = [name.strip() for name in names["name"].split(";") if name.strip()] or [""]
                if not first:
                    continue
                if tag == "highway=services" and COMPANIES.match(first):
                    others.append(COMPANIES.sub("", first, count=1))
                names = names | {"name": first}
                if others:
                    names["alt_name"] = ";".join([*others, *filter(None, [names.get("alt_name")])])
                entry = dict(kind=landmark["kind"], osm=landmark["osm"], names=names, tag=tag, shape=shape,
                             size=size(shape), position=middle(shape))  # fmt: skip
                found[tag, normalised(first)].append(entry)
        self.found = []
        for (tag, _), entries in sorted(found.items()):
            entries.sort(key=lambda entry: (-entry["size"], entry["kind"], entry["osm"]))
            kept = []
            for entry in entries:
                # the two sides of a motorway can have service areas with the same name
                if tag == "highway=services" or not any(
                    metres(entry["position"], other["position"]) < SAME_THING for other in kept
                ):
                    kept.append(entry)
            self.found += kept
        self._add_islands(objects)

    def _add_islands(self, objects):
        islands = [entry for entry in self.found if entry["tag"] == "natural=coastline"]
        self.found = [entry for entry in self.found if entry["tag"] != "natural=coastline"]
        names = {normalised(entry["names"]["name"]) for entry in islands}
        known = defaultdict(list)
        rocks = [poi for poi in objects["pois"] if poi["tags"].get("natural") not in (None, "coastline")]
        for other in objects["places"] + rocks:
            for name in {normalised(name) for name in other["names"].values()} & names:
                if other["position"]:
                    known[name].append(other["position"])
        self.islands = 0
        for entry in islands:
            name, position = normalised(entry["names"]["name"]), entry["position"]
            if any(metres(position, other) < SAME_PLACE for other in known[name]):
                continue
            known[name].append(position)
            true_size = shapely.area(entry["shape"]) * numpy.cos(numpy.radians(position[0] / 1e6)) ** 2
            objects["places"].append(dict(
                kind=entry["kind"], osm=entry["osm"], place="island" if true_size >= ISLAND else "islet",
                names=entry["names"], population=0, position=position, postcode=None))  # fmt: skip
            self.islands += 1

    def missing(self, streets, pois):
        """
        The ones that the index doesn't have yet

        :param pois: names and positions of the points of interest
        """
        names = {normalised(entry["names"]["name"]) for entry in self.found}
        known = defaultdict(list)
        for name, position in pois:
            if name and normalised(name) in names:
                known[normalised(name)].append(position)
        ret = []
        for entry in self.found:
            name, position = entry["names"]["name"], entry["position"]
            is_road = entry["tag"] in ("junction=yes", "man_made=bridge", "man_made=tunnel")
            # many roundabouts and bridges have their name as the one of the street
            if is_road and streets.named(name, position):
                continue
            words = []
            if entry["tag"] != "highway=services":
                if any(metres(position, other) < SAME_POI for other in known[normalised(name)]):
                    continue
            else:  # its petrol station often has the same name, but isn't what somebody means with it
                words = ["services", *streets.main_roads_near(position, NEAR_ROAD)]
            ret.append(entry | {"words": words})
        return ret
