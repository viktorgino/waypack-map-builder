"""Makes the files for the download and the manifest, chapters 1 and 2 of the format.

    python3 -m waypack.manifest <region id> <build> <time of the data> <folder with the parts> <folder for the download>
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import shapely

from waypack import normaliser, pmtiles, regions, routing, valhalla_tar
from waypack.package import DOWNLOADS, MANIFEST, PARTS, VARIANT, check_download, sha256

VERSION = "1.0"  # of the format, and of each part
MIN_NAVIT = "0.6.0"
# Data of a newer patch version is compatible, but only this one was tried
ENGINE_MIN = "3.9.3"
PROFILES = ["car", "truck", "motorcycle", "moped", "bus", "taxi"]
ATTRIBUTION = {
    "text": "© OpenStreetMap contributors",
    "url": "https://www.openstreetmap.org/copyright",
    "licence": "ODbL-1.0",
    "licence_url": "https://opendatacommons.org/licenses/odbl/1-0/",
    "parts": ["tiles", "search", "routing"],
}


def compress(source, target):
    """One thread, because the result would depend on their number otherwise. The device allows a window of 128 MB."""
    subprocess.run(["zstd", "-19", "--long=27", "--single-thread", "-q", "-f", source, "-o", target], check=True)


def part(kind, folder, downloads, **more):
    path = folder / PARTS[kind]
    download, compression = DOWNLOADS[kind]
    if compression == "none":
        shutil.copyfile(path, downloads / download)
    else:
        compress(path, downloads / download)
    # now, because the checksums and the next parts of a large region take long
    check_download(downloads.iterdir())
    describe = lambda file: {"name": file.name, "size": file.stat().st_size, "sha256": sha256(file)}  # noqa: E731
    return {
        "part": kind,
        "version": VERSION,
        "required": kind == "tiles",
        **more,
        "installed": describe(path),
        "download": describe(downloads / download) | {"compression": compression},
    }


def write(path, manifest):
    """The coordinates in one line, everything else so that somebody can read it"""
    coordinates = json.dumps(manifest["area"]["coordinates"], separators=(",", ":"))
    short = manifest | {"area": manifest["area"] | {"coordinates": "@"}}
    text = json.dumps(short, ensure_ascii=False, indent=2).replace('"@"', coordinates)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def main(region_id, build, osm_time, folder, downloads):
    region, folder, downloads = regions.find(region_id), Path(folder), Path(downloads)
    outline = region.outline()
    zooms = sorted({pmtiles.tile_zxy(entry.tile)[0] for entry in pmtiles.Archive(folder / PARTS["tiles"]).entries})
    routes = valhalla_tar.read(folder / PARTS["routing"])
    versions = {tile.version for tile in routes}
    if len(versions) != 1:
        raise SystemExit("The tiles for the routes come from several versions of Valhalla")
    # the date in this variable makes two builds the same, see https://reproducible-builds.org/specs/source-date-epoch/
    created = int(os.environ.get("SOURCE_DATE_EPOCH") or time.time())
    manifest = {
        "format": "waypack",
        "version": VERSION,
        "region": region.id,
        "name": region.name,
        **({"parent": region.parent} if region.parent else {}),
        "build": int(build),
        "osm_time": osm_time,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created)),
        "min_navit": MIN_NAVIT,
        "bounds": [round(value, 6) for value in outline.bounds],
        "edge": "cut",  # an extract of a region lacks what is on the other side of its border
        "area": json.loads(shapely.to_geojson(outline)),
        "languages": region.languages,
        "countries": region.countries,
        "timezones": region.timezones,
        "parts": [
            part("tiles", folder, downloads, maxzoom=zooms[-1], zooms=zooms),
            part("search", folder, downloads, normaliser=normaliser.VERSION),
            part("routing", folder, downloads, variant=VARIANT, profiles=PROFILES, tiles=len(routes),
                 engine="valhalla", engine_version=versions.pop(), engine_min=ENGINE_MIN,
                 dataset=routing.dataset(build, region, VARIANT), joins=False, elevation=False),
        ],
        "attribution": [ATTRIBUTION],
    }  # fmt: skip
    write(folder / MANIFEST, manifest)
    shutil.copyfile(folder / MANIFEST, downloads / MANIFEST)
    check_download(downloads.iterdir())
    for entry in manifest["parts"]:
        sizes = [entry[form]["size"] / 1e6 for form in ("installed", "download")]
        print(f"{entry['part']}: {sizes[0]:.1f} MB, {sizes[1]:.1f} MB to load")


if __name__ == "__main__":
    main(*sys.argv[1:])
