"""Reads routing.tar, chapter 4 of the format. Like Navit it checks everything before Valhalla opens the file."""

import mmap
import struct
from collections import namedtuple

BLOCK = 512
HEADER_SIZE = 272
MAX_TILES, MAX_TILE_SIZE = 100_000, 256 << 20
TILES = [90 * 45, 360 * 180, 1440 * 720]  # of the whole world for each level, squares of 4, 1 and 0.25 degrees

Tile = namedtuple("Tile", "level number offset size version dataset")


def read(path):
    """The tiles with what their headers say. Raises an error if Navit would refuse the file."""
    with open(path, "rb") as file:
        data = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
    if data[:10] != b"index.bin\0" or data[257:262] != b"ustar" or data[156:157] not in (b"0", b"\0"):
        raise ValueError("the index isn't the first file")
    size = int(data[124:135], 8)
    if not size or size % 16 or size // 16 > MAX_TILES or BLOCK + size > len(data):
        raise ValueError("the index has a wrong size")
    ret, end = [], BLOCK + size
    for offset, identity, length in sorted(struct.iter_unpack("<QII", data[BLOCK : BLOCK + size])):
        level, number = identity & 7, identity >> 3 & 0x3FFFFF
        if level >= len(TILES) or number >= TILES[level] or identity >> 25:
            raise ValueError(f"a tile with the number {identity} can't exist")
        if offset % BLOCK or offset < end or not HEADER_SIZE <= length <= MAX_TILE_SIZE or offset + length > len(data):
            raise ValueError(f"tile {number} of level {level} has a wrong place in the file")
        end = offset + length
        header = data[offset : offset + HEADER_SIZE]
        # the fields of GraphTileHeader that Navit looks at
        own = struct.unpack_from("<Q", header)[0] & (1 << 46) - 1
        version = header[16:32].split(b"\0")[0].decode("ascii")
        dataset = struct.unpack_from("<Q", header, 32)[0]
        ret.append(Tile(level, number, offset, length, version, dataset))
        if own != identity:
            raise ValueError(f"tile {number} of level {level} has another number in its header")
    if len({(tile.level, tile.number) for tile in ret}) != len(ret):
        raise ValueError("a tile is there twice")
    return ret
