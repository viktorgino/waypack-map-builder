"""What has to be done with Valhalla's own library: its default settings, making its tiles the same in each build, and
trying routes.

    python3 -m waypack.valhalla_tiles settings
    python3 -m waypack.valhalla_tiles clean <folder with tiles> <YYYY-MM-DD>
    python3 -m waypack.valhalla_tiles ask <settings.json> < requests

This is a program of its own because of the licences: the library contains parts under the Apache License 2.0, which don't
go together with code that is under version 2 of the GPL only. So nothing of Navit or maptool may be copied into this
file, and it doesn't import other files. This file is under version 2 of the GPL as well, with the additional
permission to combine it with Valhalla and the libraries in it.
"""

import datetime
import hashlib
import json
import struct
import sys
from pathlib import Path

import valhalla
from valhalla.baldr import GraphTileHeader
from valhalla.mjolnir import set_tileset_build_id

VERSION = "3.9.3"  # the places in a tile were only checked with this one
PIVOT = datetime.date(2014, 1, 1)
HEADER_SIZE = 272
RESTRICTIONS = 96  # in the header: where the restrictions over several roads are, and where the next part begins

# The bits of such a restriction that say on which days and at which times it is valid, in its three numbers
HAS_TIMES = 1 << 46
TIMES = (0xFFFF_8000_0000_0000, 0xFFFF_C000_0000_0000, 0x0000_00FF_FFE0_0000)


def print_settings():
    print(json.dumps(valhalla.get_config(tile_extract="", tile_dir="")))


def clear_unused(data):
    """Valhalla doesn't set the times of a restriction that is always valid. They have what was in the memory before."""
    forward, _, end = struct.unpack_from("<3I", data, RESTRICTIONS)
    while forward < end:
        numbers = struct.unpack_from("<3Q", data, forward)
        if not numbers[0] & HAS_TIMES:
            struct.pack_into("<3Q", data, forward, *(number & ~times for number, times in zip(numbers, TIMES)))
        forward += 24 + 8 * (numbers[2] >> 16 & 31)  # the roads between the first and the last one follow
    if forward != end:
        raise SystemExit("The restrictions of a tile can't be read")


def clean(folder, date):
    """Removes everything that would be different in another build of the same data, also the day of the build"""
    days = (datetime.date.fromisoformat(date) - PIVOT).days
    for path in sorted(Path(folder).rglob("*.gph")):
        data = bytearray(path.read_bytes())
        clear_unused(data)
        path.write_bytes(data)
        header = GraphTileHeader.from_file(path)
        if header.version != VERSION or header.end_offset != len(data):
            raise SystemExit(f"{path} is from Valhalla {header.version}, this program knows {VERSION}")
        header.date_created = days
        header.tile_checksum = int.from_bytes(hashlib.sha256(data[HEADER_SIZE:]).digest()[:6], "little")
        header.save(path)
    # a number for all tiles together, made of their checksums
    set_tileset_build_id(str(folder))


def ask(settings):
    """Each line is a request: {"action": "route" or "locate", ...}. Writes an answer for each of them."""
    actor = valhalla.Actor(json.loads(Path(settings).read_text(encoding="utf-8")))
    for line in sys.stdin:
        request = json.loads(line)
        action = request.pop("action")
        try:
            answer = json.loads(getattr(actor, action)(json.dumps(request)))
        except Exception as error:  # what there is depends on the version
            answer = {"error": str(error)}
        print(json.dumps(answer))


if __name__ == "__main__":
    {"settings": print_settings, "clean": clean, "ask": ask}[sys.argv[1]](*sys.argv[2:])
