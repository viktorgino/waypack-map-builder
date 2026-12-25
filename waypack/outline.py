"""Makes the outline of a region, only needed once for a new region or if its border has changed.

    curl -o relation.osm https://api.openstreetmap.org/api/0.6/relation/<id>/full
    python3 -m waypack.outline <region id> relation.osm

The result is regions/<region id>/outline.geojson with at most 2,000 points, the limit of the manifest. It is in the
repository, so that each build has the same one, and because extracts lack parts of the lines at their edge.
It contains data of OpenStreetMap, (c) OpenStreetMap contributors, under the ODbL.
"""

import json
import sys
import xml.etree.ElementTree as ElementTree

import shapely
import shapely.affinity

from waypack import regions
from waypack.projection import METRES_PER_DEGREE, cosine

MAX_POINTS = 2000


def read_polygon(path, relation_id):
    tree = ElementTree.parse(path)
    nodes = {node.get("id"): (float(node.get("lon")), float(node.get("lat"))) for node in tree.iter("node")}
    ways = {way.get("id"): [nodes[nd.get("ref")] for nd in way.iter("nd")] for way in tree.iter("way")}
    relation = next(r for r in tree.iter("relation") if r.get("id") == str(relation_id))
    lines = {"outer": [], "inner": []}
    for member in relation.iter("member"):
        if member.get("type") == "way":
            lines[member.get("role") or "outer"].append(shapely.LineString(ways[member.get("ref")]))
    areas = {}
    for role in lines:
        polygons, cuts, dangles, _ = shapely.polygonize_full(lines[role])
        if not shapely.is_empty(cuts) or not shapely.is_empty(dangles):
            raise SystemExit(f"The lines of relation {relation_id} aren't closed")
        areas[role] = shapely.union_all(shapely.get_parts(polygons))
    return shapely.difference(areas["outer"], areas["inner"])


def simplified(polygon):
    """The least simple one that has few enough points, and its largest error in metres"""
    stretch = cosine(polygon.centroid.y)
    flat = shapely.affinity.scale(polygon, stretch, 1, origin=(0, 0))
    low, high = 0.0, 0.1
    for _ in range(30):
        tolerance = (low + high) / 2
        if shapely.get_num_coordinates(shapely.simplify(flat, tolerance)) > MAX_POINTS:
            low = tolerance
        else:
            high = tolerance
    result = shapely.affinity.scale(shapely.simplify(flat, high), 1 / stretch, 1, origin=(0, 0))
    return shapely.set_precision(result, 1e-6), high * METRES_PER_DEGREE


def main(region_id, path):
    region = regions.find(region_id)
    polygon, error = simplified(read_polygon(path, region.outline_relation))
    if polygon.geom_type == "Polygon":
        polygon = shapely.MultiPolygon([polygon])
    polygon = shapely.normalize(polygon)
    coordinates = [
        [[[round(x, 6), round(y, 6)] for x, y in ring.coords] for ring in (part.exterior, *part.interiors)]
        for part in polygon.geoms
    ]
    region.folder.mkdir(exist_ok=True)
    text = json.dumps({"type": "MultiPolygon", "coordinates": coordinates}, separators=(",", ":"))
    (region.folder / "outline.geojson").write_text(text + "\n", encoding="utf-8", newline="\n")
    count = shapely.get_num_coordinates(polygon)
    print(f"{region_id}: {count} points in {len(polygon.geoms)} areas, largest error {error:.0f} m")


if __name__ == "__main__":
    main(*sys.argv[1:])
