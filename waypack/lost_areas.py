"""Compares the areas of an extract with the ones in the tiles, because Tilemaker lost some of them without a word.

    python3 -m waypack.lost_areas <extract.osm.pbf> <tiles.pmtiles> [<number of tiles>]

It is part of check_content, which looks at random tiles only. Alone it compares all tiles of the last level, or as many
as one wants, and lists every difference, also areas in tiles that the map doesn't have.

The areas of the extract are put together by osmium and get their types here, so they take another way than the ones in
the tiles. The sea isn't compared, because it doesn't come from the extract.
"""

import json
import random
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import numpy
import shapely

from waypack import pmtiles, vector_tile
from waypack.projection import position_in, tile_box
from waypack.tiles import LEVELS, PROFILE

LEVEL = LEVELS[0]
EXTENT = 4096
# Units of the tile. What is narrower than twice this can come from rounding, on both sides of an area.
ROUNDED = 1.3
SMALL = 12  # square units, 1.6 square metres in Wales. A smaller rest of a difference isn't worth a word.
TILE = shapely.box(0, 0, EXTENT, EXTENT)


class Types:
    """What the profile makes of an area. The same rules as in tiles.lua, in another program."""

    def __init__(self, folder=PROFILE):
        self._rules = defaultdict(list)
        for line in (folder / "rules.txt").read_text(encoding="utf-8").splitlines():
            if line.startswith("w "):
                _, condition, kind = line.split()
                tags = [tag.split("=") for tag in condition.split(",")]
                self._rules[tags[0][0]].append((tags, kind))
        lines = (folder / "levels.txt").read_text(encoding="utf-8").splitlines()
        first = {line.split()[0]: int(line.split()[1]) for line in lines if line and not line.startswith("#")}
        self._known = {kind for kind, level in first.items() if kind.startswith("poly_") and level <= LEVEL}

    def of(self, tags):
        words = {"yes": "1", "true": "1", "no": "0", "false": "0"}
        tags = {key: words.get(value, "_".join(value.split(" "))) for key, value in tags.items() if value}
        building = tags.get("building", "0") != "0"
        best, ret = 1, set()
        for key in self._rules.keys() & tags.keys():
            for rule, kind in self._rules[key] if key != "building" or building else ():
                if all(tags.get(key) == value or value == "*" and key in tags for key, value in rule):
                    score = sum(2 if value == "*" else 4 for _, value in rule)
                    ret = ret | {kind} if score == best else {kind} if score > best else ret
                    best = max(best, score)
        return (ret | {"poly_building"} if building else ret) & self._known


def read_areas(extract, chosen, folder):
    """
    The areas that touch some tiles, from osmium

    :param chosen: addresses (z, x, y), or `None` for all
    :return: generator of (type and id in OpenStreetMap, tags, shape in degrees)
    """
    source = extract
    if chosen is not None:
        source, outline = folder / "part.osm.pbf", folder / "tiles.geojson"
        boxes = shapely.multipolygons([shapely.box(*tile_box(*tile)) for tile in chosen])
        outline.write_text(shapely.to_geojson(boxes), encoding="utf-8")
        subprocess.run(["osmium", "extract", "--no-progress", "--strategy", "smart", "--polygon", outline, "--output",
                        source, extract], check=True)  # fmt: skip
    # The outlines of countries, counties and other relations of this type aren't areas on the map, see tiles.lua
    command = ["osmium", "tags-filter", "--no-progress", "--omit-referenced", "--output-format", "opl", "--output", "-",
               source, "r/type=boundary"]  # fmt: skip
    lines = subprocess.run(command, stdout=subprocess.PIPE, encoding="utf-8", check=True).stdout.splitlines()
    outlines = {line.split(" ", 1)[0].replace("r", "relation ") for line in lines}
    command = ["osmium", "export", "--no-progress", "--geometry-types", "polygon", "--attributes", "type,id",
               "--output-format", "geojsonseq", "--format-option", "print_record_separator=false", source]  # fmt: skip
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8") as process:
        # without any area there is one empty line
        for feature in map(json.loads, filter(str.strip, process.stdout)):
            tags = feature["properties"]
            name = f"{tags.pop('@type')} {tags.pop('@id')}"
            if name.startswith("relation"):
                tags["type"] = "multipolygon"  # osmium leaves it out, and a rule asks for it
            if name not in outlines:
                yield name, tags, shapely.from_geojson(json.dumps(feature["geometry"]))
    if process.returncode != 0:
        raise SystemExit("osmium can't read the areas of the extract")


def to_units(points):
    """Positions in degrees as units of the tiles, counted from the north-west corner of the world"""
    lng, lat = points[:, 0], numpy.radians(numpy.clip(points[:, 1], -85, 85))
    line = (1 - numpy.arcsinh(numpy.tan(lat)) / numpy.pi) / 2
    return numpy.column_stack(((lng + 180) / 360, line)) * 2**LEVEL * EXTENT


def tiles_touching(area):
    """The addresses (x, y) of the tiles that have something of a shape in degrees"""
    shape = shapely.transform(area, to_units)
    shapely.prepare(shape)
    west, north, east, south = (int(value // EXTENT) for value in shape.bounds)
    x, y = (axis.ravel() for axis in numpy.meshgrid(range(west, east + 1), range(north, south + 1)))
    here = shapely.intersects(shape, shapely.box(x * EXTENT, y * EXTENT, (x + 1) * EXTENT, (y + 1) * EXTENT))
    return set(zip(x[here].tolist(), y[here].tolist()))


def pieces_of(area, chosen):
    """What a shape in units has in each of the chosen tiles, in the units of the tile: {(x, y): shape}"""
    west, north, east, south = (int(value // EXTENT) for value in area.bounds)
    ret = {}
    shapely.prepare(area)
    for tile in ((x, y) for x in range(west, east + 1) for y in range(north, south + 1) if (x, y) in chosen):
        corner = numpy.array(tile) * EXTENT
        box = shapely.box(*corner, *(corner + EXTENT))
        piece = area if (west, north) == (east, south) else shapely.intersection(area, box)
        if not piece.is_empty:
            ret[tile] = shapely.transform(piece, lambda points, corner=corner: points - corner)
    return ret


def signed_area(ring):
    """Twice the area, and below zero for the other direction. Shapely's is_ccw is wrong for lines that touch themselves"""
    return sum(x * next_y - next_x * y for (x, y), (next_x, next_y) in zip(ring, ring[1:]))


def shapes_of(feature):
    """
    Lines that go the other way round are holes in the one before them.

    :return: the area of a feature in its tile, and what more than one of its parts cover
    """
    parts, outer = [], 0
    for ring in vector_tile.lines(feature):
        area = signed_area(ring)
        if len(ring) < 4 or area == 0:
            continue  # Tilemaker writes a few of them, and they have no direction
        if area * outer >= 0:
            parts.append([ring])
            outer = area
        else:
            parts[-1].append(ring)
    parts = numpy.array([shapely.Polygon(ring, holes) for ring, *holes in parts], dtype=object)
    # Rounding can put a hole on the edge of its area. The other method of make_valid fills such a hole.
    parts = shapely.intersection(shapely.make_valid(parts, method="structure", keep_collapsed=False), TILE)
    # In the whole area nobody sees any more that a part of it was there twice
    one, other = shapely.STRtree(parts).query(parts, "intersects")
    pairs = one < other
    return shapely.union_all(parts), shapely.union_all(shapely.intersection(parts[one[pairs]], parts[other[pairs]]))


def is_wide(shape):
    """Whether it is more than rounding makes"""
    return shape.area >= SMALL and shapely.buffer(shape, -ROUNDED).area >= SMALL


def compare(wanted, found, all_known=True):
    """
    Looks for the same shape for each one

    :param wanted: [(name, shape)] of the extract
    :param found: shapes of the tile
    :param all_known: whether `wanted` has everything that can be in the tile
    :return: the ones without a partner, as [(what is wrong, shape)]
    """
    ret, tree, free = [], shapely.STRtree(found), set(range(len(found)))
    for name, shape in sorted(wanted, key=lambda entry: -entry[1].area):
        near = [i for i in tree.query(shape, "intersects").tolist() if i in free]
        others = [(shapely.symmetric_difference(shape, found[i]), i) for i in near]
        difference, best = min(others, key=lambda other: other[0].area, default=(shape, None))
        if best is not None and not is_wide(difference):
            free.remove(best)
        elif is_wide(shape):
            ret.append((f"{name} is missing or has another shape", shape))
    used = [found[i] for i in range(len(found)) if i not in free]
    for shape in (found[i] for i in sorted(free) if is_wide(found[i])):
        if any(not is_wide(shapely.symmetric_difference(shape, other)) for other in used):
            ret.append(("an area is there twice", shape))
        elif all_known:
            ret.append(("an area isn't in the data", shape))
        used.append(shape)
    return ret


def differences(extract, archive, number=None, complete=None):
    """
    :param number: how many random tiles, or `None` for all
    :param complete: a shape in degrees. An area in there may not be missing even if the map doesn't have its tile. If
                     it is `None`, that are the bounds of the map.
    :return: [(square units, what is wrong, type, position in millionths of a degree)], and how many pieces and tiles
             were compared. With random tiles there is nothing about areas that aren't in the data: osmium doesn't cut
             out an area around a tile if none of its points is in the tile.
    """
    entries = {}
    for entry in archive.entries:
        for i in range(entry.run):
            level, *tile = pmtiles.tile_zxy(entry.tile + i)
            if level == LEVEL:
                entries[tuple(tile)] = entry
    if complete is None:
        header = archive.header
        complete = shapely.box(*(value / 1e7 for value in (header.west, header.south, header.east, header.north)))
    tiles = entries.keys() | tiles_touching(complete)
    if number is not None and number < len(tiles):
        tiles = set(random.Random(1).sample(sorted(tiles), number))
    else:
        number = None
    types, wanted = Types(), defaultdict(list)
    with tempfile.TemporaryDirectory() as folder:
        chosen = number and [(LEVEL, *tile) for tile in tiles]
        for name, tags, shape in read_areas(extract, chosen, Path(folder)):
            kinds = types.of(tags)
            if kinds:
                shape = shapely.make_valid(shapely.transform(shape, to_units))
                for tile, piece in pieces_of(shape, tiles).items():
                    # as bytes, because the shapes of a whole region need gigabytes
                    wanted[tile] += [(kind, name, shapely.to_wkb(piece)) for kind in kinds]
    ret, total = [], 0
    for tile in sorted(tiles):
        kinds = defaultdict(lambda: ([], []))
        for kind, name, piece in wanted.pop(tile, ()):
            kinds[kind][0].append((name, shapely.from_wkb(piece)))
            total += 1
        doubled = defaultdict(list)
        for feature in vector_tile.features(archive.tile(entries[tile])) if tile in entries else ():
            kind = feature.tags["type"]
            if feature.kind == vector_tile.AREA and kind != "poly_water_tiled":
                shape, twice = shapes_of(feature)
                kinds[kind][1].append(shape)
                if is_wide(twice):
                    doubled[kind].append(("a part of an area is there twice", twice))
        for kind, (here, there) in sorted(kinds.items()):
            for what, shape in compare(here, there, number is None) + doubled[kind]:
                point = shape.representative_point()
                ret.append((round(shape.area), what, kind, position_in((LEVEL, *tile), point.x, point.y, EXTENT)))
    return sorted(ret, reverse=True), total, len(tiles)


def main(extract, tiles, number=None):
    found, pieces, count = differences(Path(extract), pmtiles.Archive(tiles), number and int(number))
    for size, what, kind, (lat, lng) in found:
        print(f"{size:9} {kind} {lat / 1e6:.6f}, {lng / 1e6:.6f} {what}")
    print(f"{len(found)} differences in {pieces} pieces of areas in {count} tiles")


if __name__ == "__main__":
    main(*sys.argv[1:])
