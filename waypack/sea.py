"""Cuts the sea of a region out of the water polygons of the whole world.

    python3 -m waypack.sea <region id> <water-polygons-split-4326.zip> <sea.geojson> <sea-pieces.geojson>

The water polygons are made from the coastlines of OpenStreetMap: https://osmdata.openstreetmap.de/data/water-polygons.html
(c) OpenStreetMap contributors, ODbL. Outside of the region there is no sea, so a map never covers the one of its
neighbour with water.

The first result has whole seas, for the levels with few tiles. For each tile Tilemaker goes through all points of the
areas in it, and the sea around Scotland has more than a million of them. So there is a second one for the other levels,
where the sea is cut into pieces.
"""

import json
import struct
import sys
import zipfile

import numpy
import shapely

from waypack import regions
from waypack.projection import tile_box

# Degrees, about 100 m. The outlines of two regions don't fit exactly, without it there would be gaps between them.
OVERLAP = 0.001
# A piece is as large as a tile of this level, and a bit more, so that Tilemaker can join them again without gaps
PIECE_LEVEL, PIECE_OVERLAP = 10, 1 / 16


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


def pieces_of(area, z=0, x=0, y=0):
    """Cuts an area into pieces. First into large ones, because each cut goes through all points."""
    west, south, east, north = tile_box(z, x, y)
    more = 360 / 2**PIECE_LEVEL * PIECE_OVERLAP
    box = shapely.box(west - more, south - more, east + more, north + more)
    if not shapely.intersects(box, area):
        return
    area = shapely.intersection(area, box)
    if z == PIECE_LEVEL:
        yield from (part for part in shapely.get_parts(area) if part.geom_type == "Polygon")
        return
    for column, line in ((0, 0), (1, 0), (0, 1), (1, 1)):
        yield from pieces_of(area, z + 1, 2 * x + column, 2 * y + line)


def write(path, areas):
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write('{"type":"FeatureCollection","features":[\n')
        for i, area in enumerate(areas):
            geometry = json.loads(shapely.to_geojson(area))
            feature = {"type": "Feature", "properties": {"type": "sea"}, "geometry": geometry}
            file.write((",\n" if i else "") + json.dumps(feature, separators=(",", ":")))
        file.write("\n]}\n")


def main(region_id, archive, result, result_in_pieces):
    outline = shapely.buffer(regions.find(region_id).outline(), OVERLAP, join_style="mitre")
    shapely.prepare(outline)
    pieces = []
    try:
        for polygon in read_polygons(archive, outline.bounds):
            if shapely.intersects(outline, polygon):
                pieces += shapely.get_parts(shapely.intersection(shapely.make_valid(polygon), outline)).tolist()
    except zipfile.BadZipFile as error:
        raise SystemExit(f"{archive} is damaged and has to be loaded again: {error}")
    pieces = [piece for piece in pieces if piece.geom_type == "Polygon" and not piece.is_empty]
    # The pieces overlap a bit. As one area it can be simplified for the lower levels without gaps between them.
    whole = shapely.normalize(shapely.union_all(pieces)) if pieces else shapely.MultiPolygon()
    parts = shapely.get_parts(whole)
    write(result, parts)
    in_pieces = [piece for part in parts for piece in pieces_of(part)]
    write(result_in_pieces, in_pieces)
    print(f"{len(parts)} areas of sea with {shapely.get_num_coordinates(whole)} points, {len(in_pieces)} pieces")


if __name__ == "__main__":
    main(*sys.argv[1:])
