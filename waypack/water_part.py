"""Cuts the surroundings of a region out of the water polygons of the whole world, for a region that is built very often.

    python3 -m waypack.water_part <region id> <water-polygons-split-4326.zip> <date of the file> <result.zip>

The result can be used instead of the whole file for this region, and only for it. The sea of the region is the same,
byte by byte. The file for the test region is made with this, so nobody has to load 0.9 GB for a test, and each test has
the same coast, although there is a new file with water polygons each day.
"""

import struct
import sys
import zipfile

import shapely

from waypack import regions, sea

MARGIN = 0.05  # degrees around the region, more than sea.py needs
README = """The water polygons of osmdata.openstreetmap.de around the region '{region}', cut out of the file of {date}.
https://osmdata.openstreetmap.de/data/water-polygons.html

(c) OpenStreetMap contributors, https://www.openstreetmap.org/copyright
Available under the Open Database License (ODbL) 1.0, https://opendatacommons.org/licenses/odbl/1-0/
"""


def record(number, polygon):
    """A polygon as a shapefile has it"""
    rings = [ring.coords for ring in (polygon.exterior, *polygon.interiors)]
    starts = [sum(map(len, rings[:i])) for i in range(len(rings))]
    data = struct.pack("<i4d2i", 5, *polygon.bounds, len(rings), sum(map(len, rings)))
    data += struct.pack(f"<{len(rings)}i", *starts)
    data += b"".join(struct.pack("<2d", *point) for ring in rings for point in ring)
    return struct.pack(">2i", number, len(data) // 2) + data


def main(region_id, source, date, result):
    west, south, east, north = regions.find(region_id).outline().bounds
    box = west - MARGIN, south - MARGIN, east + MARGIN, north + MARGIN
    parts = []
    for polygon in sea.read_polygons(source, box):
        cut = shapely.intersection(shapely.make_valid(polygon), shapely.box(*box))
        parts += [part for part in shapely.get_parts(cut) if part.geom_type == "Polygon"]
    records = b"".join(record(i + 1, part) for i, part in enumerate(parts))
    # the kind of the file, its size in units of two bytes, its version, and 5 for areas
    header = struct.pack(">i20xi", 9994, (100 + len(records)) // 2) + struct.pack("<2i8d", 1000, 5, *box, 0, 0, 0, 0)
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as file:
        readme = README.format(region=region_id, date=date)
        for name, content in (("README.txt", readme), ("water_polygons.shp", header + records)):
            # with a fixed date, so that the file is the same each time
            file.writestr(zipfile.ZipInfo(name), content, zipfile.ZIP_DEFLATED, 9)
    print(f"{len(parts)} areas with {shapely.get_num_coordinates(parts).sum()} points")


if __name__ == "__main__":
    main(*sys.argv[1:])
