"""Makes the routing data with Valhalla, chapter 4 of the format.

    python3 -m waypack.routing <region id> <build> <date of the data> <extract.osm.pbf> <work folder> <routing.tar>
"""

import io
import json
import os
import sqlite3
import struct
import subprocess
import sys
import tarfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

from waypack import regions

VALHALLA = Path(os.environ.get("WAYPACK_VALHALLA", "/opt/valhalla"))
VARIANT = {"car": 1}
TAR_BLOCK = 512


def dataset(build, region, variant):
    """A number that no other routing data has, so that files of different builds can't be mixed by mistake"""
    return int(build) * 10_000 + region.routing_group * 100 + VARIANT[variant]


def valhalla_program(*arguments, **options):
    """Runs a program with Valhalla's library"""
    environment = os.environ | {"PYTHONPATH": os.pathsep.join([str(VALHALLA), os.environ.get("PYTHONPATH", "")])}
    command = [sys.executable, "-m", "waypack.valhalla_tiles", *map(str, arguments)]
    return subprocess.run(command, env=environment, check=True, text=True, encoding="utf-8", **options)


def rectangle(region):
    """A box around the region with everything that an extract could have outside of it"""
    west, south, east, north = region.outline().bounds
    return west - 1, south - 1, east + 1, north + 1


def make_admins(region, settings, work):
    """
    The side of the road and the rules of the country.

    Valhalla looks for the border of the country in an extract, but the one of a region doesn't have all of it, and then
    everybody drives on the right without a message. So it gets a file with a country that has the size of the region.
    """
    if len(region.countries) != 1:
        raise SystemExit("A region with several countries needs their real borders, that isn't made yet")
    west, south, east, north = rectangle(region)
    corners = [(west, south), (east, south), (east, north), (west, north)]
    code, name = region.countries[0], region.country_names[region.countries[0]]
    tags = {"type": "boundary", "boundary": "administrative", "admin_level": "2", "name": name, "name:en": name,
            "ISO3166-1": code, "ISO3166-1:alpha2": code}  # fmt: skip
    text = '<osm version="0.6">\n'
    for i, (x, y) in enumerate(corners):
        text += f'<node id="{i + 1}" version="1" lon="{x:.6f}" lat="{y:.6f}"/>\n'
    text += '<way id="1" version="1">' + "".join(f'<nd ref="{i}"/>' for i in (1, 2, 3, 4, 1)) + "</way>\n"
    text += '<relation id="1" version="1"><member type="way" ref="1" role="outer"/>'
    text += "".join(f"<tag k={quoteattr(k)} v={quoteattr(v)}/>" for k, v in tags.items()) + "</relation>\n</osm>\n"
    (work / "country.osm").write_text(text, encoding="utf-8")
    subprocess.run(["osmium", "cat", "--overwrite", work / "country.osm", "-o", work / "country.osm.pbf"], check=True)
    program = VALHALLA / "valhalla/bin/valhalla_build_admins"
    subprocess.run([program, "-c", settings, work / "country.osm.pbf"], check=True)


def make_timezones(region, path):
    """For restrictions at certain times. With one time zone in the region its borders aren't needed."""
    if len(region.timezones) != 1:
        raise SystemExit("A region with several time zones needs their real borders, that isn't made yet")
    west, south, east, north = rectangle(region)
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.enable_load_extension(True)
    db.load_extension("mod_spatialite")
    db.execute("select InitSpatialMetaData(1)")
    db.execute("create table tz_world(TZID text)")
    db.execute("select AddGeometryColumn('tz_world', 'geom', 4326, 'MULTIPOLYGON', 2)")
    box = f"MULTIPOLYGON((({west} {south},{east} {south},{east} {north},{west} {north},{west} {south})))"
    db.execute("insert into tz_world values(?, GeomFromText(?, 4326))", (region.routing_timezones[0], box))
    db.execute("select CreateSpatialIndex('tz_world', 'geom')")
    db.commit()
    db.close()


def make_settings(work, build, region, variant):
    settings = json.loads(valhalla_program("settings", stdout=subprocess.PIPE).stdout)
    tiles = settings["mjolnir"]
    for key in ("traffic_extract", "landmarks", "transit_dir", "transit_feeds_dir", "tile_extract"):
        tiles.pop(key, None)
    settings["additional_data"].pop("elevation", None)
    tiles |= {
        "tile_dir": str(work / "valhalla"),
        "admin": str(work / "admins.sqlite"),
        "timezone": str(work / "timezones.sqlite"),
        "dataset_id": dataset(build, region, variant),
        "include_driving": True,
        "include_bicycle": variant == "all",
        "include_pedestrian": variant == "all",
        "include_driveways": True,
        "include_construction": False,
        "hierarchy": True,
        "shortcuts": True,
    }
    tiles["data_processing"]["build_bounding_circles"] = False
    settings["logging"]["type"] = "std_out"
    path = work / "valhalla.json"
    path.write_text(json.dumps(settings, indent=1), encoding="utf-8")
    return path


def write_tar(folder, path):
    """One tar file with an index in front, so that Valhalla finds its tiles without reading the whole file"""
    files = sorted(folder.rglob("*.gph"), key=lambda file: file.relative_to(folder).parts)
    if not files:
        raise SystemExit("Valhalla has made no tiles")
    blocks = lambda size: (size + TAR_BLOCK - 1) // TAR_BLOCK * TAR_BLOCK  # noqa: E731
    offset, index = TAR_BLOCK + blocks(16 * len(files)), b""
    for file in files:
        level, *digits = file.relative_to(folder).with_suffix("").parts
        size = file.stat().st_size
        index += struct.pack("<QII", offset + TAR_BLOCK, int(level) | int("".join(digits)) << 3, size)
        offset += TAR_BLOCK + blocks(size)
    # no times and no owners, so that two builds are the same
    with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as tar:
        entry = tarfile.TarInfo("index.bin")
        entry.size = len(index)
        tar.addfile(entry, io.BytesIO(index))
        for file in files:
            entry = tarfile.TarInfo(file.relative_to(folder).as_posix())
            entry.size = file.stat().st_size
            with open(file, "rb") as content:
                tar.addfile(entry, content)
    print(f"{len(files)} tiles, {path.stat().st_size / 1e6:.1f} MB")


def main(region_id, build, date, extract, work, result):
    region, work = regions.find(region_id), Path(work).resolve()
    (work / "valhalla").mkdir()
    settings = make_settings(work, build, region, "car")
    make_admins(region, settings, work)
    make_timezones(region, work / "timezones.sqlite")
    program = VALHALLA / "valhalla/bin/valhalla_build_tiles"
    # Several threads can write the same tile at once, and then a restriction gets lost now and then
    subprocess.run([program, "-c", settings, "-j", "1", extract], check=True)
    valhalla_program("clean", work / "valhalla", date)
    write_tar(work / "valhalla", Path(result))


if __name__ == "__main__":
    main(*sys.argv[1:])
