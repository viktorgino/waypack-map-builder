"""Cuts the sea of a region out of the water polygons of the whole world.

    python3 -m waypack.sea <region id> <water-polygons-split-4326.zip> <sea.geojson>

The water polygons are made from the coastlines of OpenStreetMap: https://osmdata.openstreetmap.de/data/water-polygons.html
(c) OpenStreetMap contributors, ODbL. Outside of the region there is no sea, so a map never covers the one of its
neighbour with water.
"""

import json
import struct
import sys
import zipfile

import numpy
import shapely

from waypack import regions

# Degrees, about 100 m. The outlines of two regions don't fit exactly, without it there would be gaps between them.
OVERLAP = 0.001


def read_polygons(archive, box):
    """The polygons of a shapefile in a ZIP archive that touch a box"""
    west, south, east, north = box
    with zipfile.ZipFile(archive) as files:
        name = next(name for name in files.namelist() if name.endswith(".shp"))
        with files.open(name) as file:
            header = file.read(100)
            if struct.unpack(">i", header[:4])[0] != 9994 or struct.unpack("<i", header[32:36])[0] != 5:
                raise SystemExit(f"{archive} has no shapefile with areas")
            while head := file.read(8):
                size = struct.unpack(">i", head[4:])[0] * 2
                record = file.read(size)
                if len(head) != 8 or len(record) != size:
                    raise SystemExit(f"{archive} ends too early")
                if struct.unpack_from("<i", record)[0] != 5:
                    continue
                left, bottom, right, top = struct.unpack_from("<4d", record, 4)
                if left > east or right < west or bottom > north or top < south:
                    continue
                parts, count = struct.unpack_from("<2i", record, 36)
                starts = [*struct.unpack_from(f"<{parts}i", record, 44), count]
                points = numpy.frombuffer(record, "<f8", count * 2, 44 + parts * 4).reshape(-1, 2)
                rings = [shapely.linearrings(points[a:b]) for a, b in zip(starts, starts[1:])]
                # the first line is the border, the others are islands
                yield shapely.polygons(rings[0], rings[1:] or None)


def main(region_id, archive, result):
    outline = shapely.buffer(regions.find(region_id).outline(), OVERLAP, join_style="mitre")
    shapely.prepare(outline)
    pieces = []
    for polygon in read_polygons(archive, outline.bounds):
        if shapely.intersects(outline, polygon):
            pieces += shapely.get_parts(shapely.intersection(shapely.make_valid(polygon), outline)).tolist()
    pieces = [piece for piece in pieces if piece.geom_type == "Polygon" and not piece.is_empty]
    # The pieces overlap a bit. As one area it can be simplified for the lower levels without gaps between them.
    whole = shapely.normalize(shapely.union_all(pieces)) if pieces else shapely.MultiPolygon()
    parts = shapely.get_parts(whole)
    with open(result, "w", encoding="utf-8", newline="\n") as file:
        file.write('{"type":"FeatureCollection","features":[\n')
        for i, part in enumerate(parts):
            geometry = json.loads(shapely.to_geojson(part))
            feature = {"type": "Feature", "properties": {"type": "sea"}, "geometry": geometry}
            file.write(json.dumps(feature, separators=(",", ":")) + (",\n" if i + 1 < len(parts) else "\n"))
        file.write("]}\n")
    print(f"{len(parts)} areas of sea with {shapely.get_num_coordinates(whole)} points")


if __name__ == "__main__":
    main(*sys.argv[1:])
