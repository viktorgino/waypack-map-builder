"""Makes the tiles for drawing the map with Tilemaker, chapter 3 of the format.

    python3 -m waypack.tiles <region id> <extract.osm.pbf> <sea.geojson> <sea-pieces.geojson> <alerts.txt>
                             <work folder> <tiles.pmtiles>

What is in the tiles is decided in profile/: tiles.lua and its tables.
"""

import gzip
import json
import os
import subprocess
import sys
from pathlib import Path

import shapely

from waypack import pmtiles, regions, vector_tile
from waypack.projection import tile_box
from waypack.sea import PIECE_LEVEL

PROFILE = Path(__file__).resolve().parent.parent / "profile"

# Navit uses the next one for the levels between these. They have to be the same as in tiles.lua.
LEVELS = [14, 12, 10, 8, 6, 4, 2, 0]
LAYERS = ["area", "water", "building", "waterway", "line", "street", "place", "poi", "housenumber"]
# Up to here the coast is simplified twice as much as other areas. The one of the Outer Hebrides with all of its lochs
# had 35,000 points in a tile of level 10, and the format allows 32,768. The error is still at most half a pixel.
SIMPLE_SEA = 10
POINTS = {"place", "poi", "housenumber"}
ATTRIBUTION = '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>'


def layer(name, level):
    ret = {"minzoom": level, "maxzoom": level}
    if name in POINTS:
        ret["combine_points"] = False
    if level < LEVELS[0]:
        ret["write_to"] = name
        if name not in POINTS:
            # about the size of a unit of the tile, which is a bit less than a pixel
            ret |= {"simplify_below": level + 1, "simplify_level": round(360 / 2**level / 4096, 9), "simplify_ratio": 1}
    return ret


def configuration(region, sea, sea_in_pieces, bounds):
    """Tilemaker has one range of levels for each layer, so there is a layer for each level. They are written into the
    same layer of the map."""
    layers = {}
    for name in LAYERS:
        for level in LEVELS:
            layers[name if level == LEVELS[0] else f"{name}{level}"] = layer(name, level)
    for level in LEVELS:
        # the pieces are one area again in each tile
        source = (
            {"source": str(sea_in_pieces), "combine_polygons_below": level + 1}
            if level >= PIECE_LEVEL
            else {"source": str(sea)}
        )
        entry = layer("water", level) | source | {"write_to": "water", "source_columns": ["type"]}
        if level <= SIMPLE_SEA:
            entry["simplify_level"] = round(entry["simplify_level"] * 2, 9)
        layers[f"sea{level}"] = entry
    settings = {
        "minzoom": LEVELS[-1],
        "maxzoom": LEVELS[0],
        "basezoom": LEVELS[0],
        "include_ids": False,
        "combine_below": LEVELS[0],
        "compress": "gzip",
        "name": region.name["en"],
        "version": "1.0",
        "description": f"Tiles of the Waypack of {region.name['en']}",
        "bounding_box": bounds,
    }
    return {"layers": layers, "settings": settings}


def useful_tiles(archive, outline):
    """
    Tilemaker also writes empty tiles. The ones for the levels in between have to go, because the next level is used
    there. Outside of the region they would say that nothing is there, although this map only doesn't know it.
    """
    shapely.prepare(outline)
    for entry in archive.entries:
        content = archive.tile(entry)
        is_empty = entry.length < 100 and not gzip.decompress(content)
        for tile in range(entry.tile, entry.tile + entry.run):
            z, x, y = pmtiles.tile_zxy(tile)
            if z in LEVELS and not (is_empty and not shapely.intersects(outline, shapely.box(*tile_box(z, x, y)))):
                yield tile, content


def described_layers(archive):
    """
    The list of layers for tools that make their style from it. Tilemaker only says where its own layers are, and the ones
    without a number are only at the last level.
    """
    layers = {layer["id"]: layer for layer in archive.metadata["vector_layers"]}
    first = {}
    for entry in archive.entries:  # the lowest levels come first
        level = pmtiles.tile_zxy(entry.tile)[0]
        if level in LEVELS and first.keys() != layers.keys():
            for name in vector_tile.layers(archive.tile(entry)):
                first.setdefault(name, level)
    # a small region can have no water at all
    return [layers[name] | {"minzoom": first[name], "maxzoom": LEVELS[0]} for name in LAYERS if name in first]


def main(region_id, extract, sea, sea_in_pieces, alerts, work, result):
    region = regions.find(region_id)
    work = Path(work)
    outline = region.outline().bounds
    margin = 0.1
    bounds = [outline[0] - margin, outline[1] - margin, outline[2] + margin, outline[3] + margin]
    config = work / "tilemaker.json"
    content = configuration(region, Path(sea).resolve(), Path(sea_in_pieces).resolve(), bounds)
    config.write_text(json.dumps(content, indent=1), encoding="utf-8")
    store = work / "tilemaker-store"
    store.mkdir(exist_ok=True)
    raw = work / "tilemaker.pmtiles"
    # With several threads the order of the features and the cuts of areas are different each time. One takes about twice
    # as long, but two builds from the same data are the same.
    environment = {
        "WAYPACK_PROFILE": str(PROFILE),
        "WAYPACK_LANGUAGES": " ".join(region.shown_languages),
        "WAYPACK_COUNTRY": region.countries[0],
        "WAYPACK_ALERTS": str(Path(alerts).resolve()),
    }
    subprocess.run(
        ["tilemaker", "--input", extract, "--output", raw, "--config", config, "--process", PROFILE / "tiles.lua",
         "--store", store, "--threads", "1", "--quiet"],
        env=os.environ | environment, check=True)  # fmt: skip

    # Tilemaker writes the tiles in another order than the format wants
    archive = pmtiles.Archive(raw)
    if (archive.header.min_zoom, archive.header.max_zoom) != (LEVELS[-1], LEVELS[0]):
        raise SystemExit("Tilemaker has written other levels")
    metadata = {
        "name": f"{region.name['en']}, tiles of a Waypack",
        "description": "Made from OpenStreetMap data, which is available under the Open Database License (ODbL)",
        "attribution": ATTRIBUTION,
        "version": "1.0",
        "type": "baselayer",
        "vector_layers": described_layers(archive),
    }
    tiles = useful_tiles(archive, region.outline())
    pmtiles.write(result, tiles, metadata, bounds, (LEVELS[-1], LEVELS[0]))
    print(f"{pmtiles.Archive(result).header.addressed} tiles, {Path(result).stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main(*sys.argv[1:])
