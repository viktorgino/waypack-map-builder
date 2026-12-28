"""Checks a finished package like Navit does before it opens one, chapter 9 of the format.

    python3 -m waypack.check_package <folder of the build> [<folder for the download>]

It needs nothing else than the package, and stops with a message at the first thing that Navit would refuse.
"""

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

from waypack import house_list, normaliser, plugs, pmtiles, valhalla_tar, vector_tile, week
from waypack.package import DOWNLOADS, MANIFEST, PARTS, sha256

MAX_MANIFEST, MAX_DEPTH, MAX_PARTS, MAX_AREA_POINTS, MAX_PART = 1_000_000, 16, 16, 2000, 64_000_000_000
MAX_DIRECTORY = 8 << 20
MAX_POINTS = 32_768
MAX_VALUE = 4 << 20
MAX_SEGMENTS = 16
MAX_HOUSES = 50_000
APPLICATION_ID = 0x4E565351


class Refused(Exception):
    pass


def need(condition, message):
    if not condition:
        raise Refused(message)


def depth(value):
    children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else None
    return 0 if children is None else 1 + max(map(depth, children), default=0)


def check_manifest(folder):
    path = folder / MANIFEST
    need(path.is_file() and not path.is_symlink(), "there is no manifest")
    data = path.read_bytes()
    need(len(data) <= MAX_MANIFEST, "the manifest is too long")
    manifest = json.loads(data)
    need(depth(manifest) <= MAX_DEPTH, "the manifest is too deep")
    need(manifest["format"] == "waypack" and manifest["version"] == "1.0", "another format")
    need(re.fullmatch("[a-z0-9-]{1,40}", manifest["region"]), "wrong id of the region")
    need(manifest["name"].get("en"), "no English name")
    need(1_000_000_000 <= manifest["build"] <= 9_999_999_999, "wrong number of the build")
    need(manifest["edge"] in ("cut", "complete"), "unknown edge")
    time = "20[0-9]{2}-[01][0-9]-[0-3][0-9]T[0-2][0-9]:[0-5][0-9]:[0-6][0-9]Z"
    need(all(re.fullmatch(time, manifest[key]) for key in ("osm_time", "created")), "wrong time")
    need(manifest["osm_time"][:10].replace("-", "") == str(manifest["build"])[:8], "build and time don't fit")
    # both are written in the same way
    need(manifest["created"] >= manifest["osm_time"], "the map was made before its data")
    need(manifest["languages"] and all(re.fullmatch("[A-Za-z0-9-]{1,35}", x) for x in manifest["languages"]),
         "wrong languages")  # fmt: skip
    need(manifest["countries"] and all(re.fullmatch("[A-Z]{2}", x) for x in manifest["countries"]), "wrong countries")
    need(manifest["timezones"], "no time zones")
    need(manifest["area"]["type"] == "MultiPolygon", "the outline isn't a MultiPolygon")
    rings = [ring for polygon in manifest["area"]["coordinates"] for ring in polygon]
    need(all(len(ring) >= 4 and ring[0] == ring[-1] for ring in rings), "a line of the outline isn't closed")
    points = [point for ring in rings for point in ring]
    need(0 < len(points) <= MAX_AREA_POINTS, "the outline has too many points")
    need(all(abs(x) <= 180 and abs(y) <= 90 for x, y in points), "the outline isn't in degrees")
    lng, lat = [p[0] for p in points], [p[1] for p in points]
    need([round(v, 6) for v in (min(lng), min(lat), max(lng), max(lat))] == manifest["bounds"], "wrong bounds")
    need(manifest["attribution"] and all(entry["text"] for entry in manifest["attribution"]), "no attribution")
    need(len(manifest["parts"]) <= MAX_PARTS, "too many parts")
    need([part["part"] for part in manifest["parts"]] == list(PARTS), "a part is missing")
    return manifest


def unpacked(path):
    """
    The content of a file that is packed with zstd, in blocks. The device only takes a window of 128 MB, and a single
    frame with nothing behind it.
    """
    listed = subprocess.run(["zstd", "--list", path], stdout=subprocess.PIPE, text=True).stdout.splitlines()
    need(len(listed) == 2 and listed[1].split()[:2] == ["1", "0"], f"{path.name} isn't a single frame of zstd")
    with subprocess.Popen(["zstd", "-dc", "--memory=128MB", "-q", path], stdout=subprocess.PIPE) as process:
        while block := process.stdout.read(1 << 20):
            yield block
    need(process.returncode == 0, f"{path.name} can't be unpacked")


def check_download_file(part, downloads, look=lambda block: None):
    """
    Compares a file for the download with the manifest, and what is in it with the file on the device

    :param look: gets all of its content, unpacked and in blocks
    """
    name = PARTS[part["part"]]
    need(part["installed"]["name"] == name, f"wrong name of {name}")
    load, path = part["download"], downloads / DOWNLOADS[part["part"]][0]
    need((load["name"], load["compression"]) == DOWNLOADS[part["part"]], f"wrong download of {name}")
    need(path.is_file() and not path.is_symlink(), f"{path.name} is missing")
    need(load["size"] == path.stat().st_size, f"{path.name} has another size")
    need(load["sha256"] == sha256(path), f"{path.name} has another checksum")
    if load["compression"] == "none":
        need((load["size"], load["sha256"]) == (part["installed"]["size"], part["installed"]["sha256"]),
             f"{name} has two different sizes or checksums")  # fmt: skip
        return
    digest, size = hashlib.sha256(), 0
    for block in unpacked(path):
        digest.update(block)
        size += len(block)
        # like the device, so that a small file can't fill the disk
        need(size <= part["installed"]["size"], f"{path.name} unpacks to more than {name}")
        look(block)
    need(size == part["installed"]["size"], f"{path.name} doesn't unpack to {name}, it has another size")
    need(digest.hexdigest() == part["installed"]["sha256"], f"{path.name} doesn't unpack to {name}")


def check_files(manifest, folder, downloads):
    need({path.name for path in folder.iterdir()} == {MANIFEST, *PARTS.values()}, "there are other files")
    for part in manifest["parts"]:
        name = PARTS[part["part"]]
        entry, path = part["installed"], folder / name
        need(entry["name"] == name and path.is_file() and not path.is_symlink(), f"{name} is missing")
        need(entry["size"] == path.stat().st_size <= MAX_PART, f"{name} has another size")
        need(entry["sha256"] == sha256(path), f"{name} has another checksum")
        if downloads is None:
            continue
        check_download_file(part, downloads)
    if downloads is not None:
        need((downloads / MANIFEST).read_bytes() == (folder / MANIFEST).read_bytes(), "other manifest")


def check_tiles(path, part):
    """All tiles are read, not only the headers"""
    archive = pmtiles.Archive(path)
    header = archive.header
    need(header.clustered == 1, "the tiles aren't in their order")
    need(max(archive.directory_sizes) <= MAX_DIRECTORY, "a directory of the tiles is too large")
    need("openstreetmap.org/copyright" in archive.metadata["attribution"], "the tiles don't name OpenStreetMap")
    end, largest, most, zooms, seen = -1, 0, 0, set(), set()
    for entry in archive.entries:
        need(entry.tile > end, "the tiles aren't in their order")
        end = entry.tile + entry.run - 1
        zooms |= {pmtiles.tile_zxy(entry.tile)[0], pmtiles.tile_zxy(end)[0]}
        if entry.offset in seen:
            continue
        seen.add(entry.offset)
        for feature in vector_tile.features(archive.tile(entry)):
            need("type" in feature.tags, "something in the tiles has no type")
            if feature.kind == vector_tile.AREA and len(feature.geometry) > 2 * MAX_POINTS:
                most = max(most, sum(map(len, vector_tile.lines(feature))))
        largest = max(largest, entry.length)
    need(sorted(zooms) == part["zooms"] == list(range(0, 15, 2)) and part["maxzoom"] == 14, "wrong levels of the tiles")
    need(most <= MAX_POINTS, f"an area has {most} points")
    print(f"tiles: {len(seen)} different ones, the largest has {largest / 1e6:.2f} MB")


def statements(db):
    clean = lambda sql: re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", sql or ""))  # noqa: E731
    rows = db.execute("select type, name, sql from sqlite_schema where name != 'sqlite_stat1'")
    return {(kind, name): clean(sql) for kind, name, sql in rows}


def open_search(path):
    """With the settings of Navit for files from outside"""
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    for option, value in (
        (sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True),
        (sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False),
        (sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False),
        (sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False),
    ):
        db.setconfig(option, value)
    db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE)
    db.execute("pragma cell_size_check=on")
    db.execute("pragma mmap_size=0")
    return db


def check_search(path, manifest, part):
    db = open_search(path)
    one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    need(one("pragma application_id") == APPLICATION_ID and one("pragma user_version") == 1000, "another index")
    need(one("pragma page_count") * one("pragma page_size") == path.stat().st_size, "the index has a wrong size")
    known = sqlite3.connect(":memory:")
    known.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
    need(statements(db) == statements(known), "the index has other tables")
    need(one("pragma quick_check") == "ok", "the index is damaged")
    meta = dict(db.execute("select key, value from meta"))
    need(meta["region"] == manifest["region"] and meta["build"] == str(manifest["build"]), "index of another build")
    need(int(meta["normaliser"]) == part["normaliser"] == normaliser.VERSION, "words of another version")
    # the structure of FTS5: a cookie of 4 bytes, later versions have a mark, then the numbers of levels and segments
    block = one("select block from words_data where id=10")
    segments = block[9 if block[4:8] == b"\xff\0\0\1" else 5]
    need(segments <= MAX_SEGMENTS, "the list of the words has too many segments")

    # each reference has to exist
    for sql in (
        "place where town not in (select id from place)", "place where area not in (select id from area)",
        "place where kind not in (select id from kind)", "area where parent not in (select id from area)",
        "street where place not in (select id from place)", "street_way where street not in (select id from street)",
        "house where street not in (select id from street)",
        "house_cell where street not in (select street from house)",
        "postcode where place not in (select id from place)", "poi where kind not in (select id from kind)",
        "poi where street not in (select id from street)", "poi where place not in (select id from place)",
        "detail where poi not in (select id from poi)",
    ):  # fmt: skip
        need(one(f"select count(*) from {sql}") == 0, f"the index has a {sql}")
    count = 0
    query = "select name, lat, lng, postcodes, list from house join street on id = street"
    for name, lat, lng, postcodes, packed in db.execute(query):
        houses = house_list.unpack(packed, (lat, lng), postcodes.split("|") if postcodes else [])
        need(0 < len(houses) <= MAX_HOUSES, f"{name} has {len(houses)} house numbers")
        count += len(houses)
    for key, read in (("hours", week.read), ("plugs", plugs.read)):
        # each of them stops with a ValueError
        for (value,) in db.execute("select distinct detail.value from detail join meta on meta.key = 'detail.' || detail.key "
                                   "where meta.value = ?", (key,)):  # fmt: skip
            read(value)
    tables = ("place", "street", "postcode", "poi", "area")
    rows = {table: one(f"select count(*) from {table}") for table in tables} | {"houses": count}
    print("search:", ", ".join(f"{name} {number}" for name, number in rows.items()))


def check_routing(path, part):
    tiles = valhalla_tar.read(path)
    need(len(tiles) == part["tiles"], "another number of tiles for the routes")
    need({tile.dataset for tile in tiles} == {part["dataset"]}, "routes of another build")
    need({tile.version for tile in tiles} == {part["engine_version"]}, "routes of another version")
    print(f"routing: {len(tiles)} tiles, the largest has {max(tile.size for tile in tiles) / 1e6:.1f} MB")


def main(folder, downloads=None):
    folder = Path(folder)
    try:
        manifest = check_manifest(folder)
        check_files(manifest, folder, Path(downloads) if downloads else None)
        parts = {part["part"]: part for part in manifest["parts"]}
        check_tiles(folder / PARTS["tiles"], parts["tiles"])
        check_search(folder / PARTS["search"], manifest, parts["search"])
        check_routing(folder / PARTS["routing"], parts["routing"])
    except (Refused, ValueError, KeyError, IndexError, OSError, sqlite3.Error) as error:
        raise SystemExit(f"{folder}: {type(error).__name__}: {error}")


if __name__ == "__main__":
    main(*sys.argv[1:])
