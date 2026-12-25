"""Reads and writes PMTiles version 3: https://github.com/protomaps/PMTiles/blob/main/spec/v3/spec.md"""

import gzip
import json
import mmap
import struct
from collections import namedtuple

HEADER = "<7sB11Q6B4iB2i"
HEADER_SIZE = 127
ROOT_END = 16384  # the header and the first directory have to be in front of it
GZIP, VECTOR = 2, 1

Entry = namedtuple("Entry", "tile run length offset")  # a run of 0 is another directory
Header = namedtuple(
    "Header",
    "magic version root_offset root_length metadata_offset metadata_length leaves_offset leaves_length data_offset "
    "data_length addressed entries contents clustered internal_compression tile_compression tile_type min_zoom max_zoom "
    "west south east north centre_zoom centre_lng centre_lat",
)


def tile_zxy(tile):
    """The address of a tile from its number on the Hilbert curve"""
    z = 0
    while tile >= 4**z:
        tile -= 4**z
        z += 1
    x = y = 0
    size = 1
    while size < 1 << z:
        rx = tile // 2 & 1
        ry = (tile ^ rx) & 1
        if ry == 0:
            if rx:
                x, y = size - 1 - x, size - 1 - y
            x, y = y, x
        x += size * rx
        y += size * ry
        tile //= 4
        size *= 2
    return z, x, y


def first_tile(zoom):
    return (4**zoom - 1) // 3


def _varint(value):
    ret = bytearray()
    while value > 127:
        ret.append(value & 127 | 128)
        value >>= 7
    ret.append(value)
    return ret


def _read_directory(data):
    offset, values = 0, []
    while offset < len(data):
        value = shift = 0
        while True:
            byte = data[offset]
            offset += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                break
        values.append(value)
    count = values[0]
    if len(values) != 1 + 4 * count:
        raise ValueError("a directory has a wrong length")
    columns = [values[1 + i * count : 1 + (i + 1) * count] for i in range(4)]
    ret, tile = [], 0
    for step, run, length, position in zip(*columns):
        tile += step
        if position == 0:
            position = ret[-1].offset + ret[-1].length
        else:
            position -= 1
        ret.append(Entry(tile, run, length, position))
    return ret


def _directory(entries):
    ret = _varint(len(entries))
    last = 0
    for entry in entries:
        ret += _varint(entry.tile - last)
        last = entry.tile
    for entry in entries:
        ret += _varint(entry.run)
    for entry in entries:
        ret += _varint(entry.length)
    for i, entry in enumerate(entries):
        follows = i and entries[i - 1].offset + entries[i - 1].length == entry.offset
        ret += _varint(0 if follows else entry.offset + 1)
    return _compress(ret)


def _compress(data):
    return gzip.compress(bytes(data), 9, mtime=0)


class Archive:
    """A file that is there. The directories are read at once, a tile when it is asked for."""

    def __init__(self, path):
        with open(path, "rb") as file:
            self.data = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
        self.header = Header._make(struct.unpack_from(HEADER, self.data))
        header = self.header
        if header.magic != b"PMTiles" or header.version != 3:
            raise ValueError(f"{path} isn't an archive of PMTiles version 3")
        if (header.internal_compression, header.tile_compression, header.tile_type) != (GZIP, GZIP, VECTOR):
            raise ValueError(f"{path} doesn't have vector tiles that are compressed with gzip")
        self.metadata = json.loads(gzip.decompress(self._part(header.metadata_offset, header.metadata_length)))
        self.directory_sizes = []
        self.entries = self._entries(header.root_offset, header.root_length, 1)

    def _part(self, offset, length):
        if offset + length > len(self.data):
            raise ValueError("a part is behind the end of the file")
        return self.data[offset : offset + length]

    def _entries(self, offset, length, level):
        if level > 4:
            raise ValueError("too many levels of directories")
        directory = gzip.decompress(self._part(offset, length))
        self.directory_sizes.append(len(directory))
        ret = []
        for entry in _read_directory(directory):
            if entry.run:
                ret.append(entry)
            else:
                ret += self._entries(self.header.leaves_offset + entry.offset, entry.length, level + 1)
        return ret

    def tile(self, entry):
        """The content of a tile as it is in the file, compressed"""
        return self._part(self.header.data_offset + entry.offset, entry.length)


def write(path, tiles, metadata, bounds, zooms):
    """
    Writes an archive with the tiles in the order of their numbers ("clustered"), so that the ones of an area are read
    together. Equal tiles are only there once.

    :param tiles: pairs of the number and the compressed content, with rising numbers
    :param bounds: west, south, east, north in degrees
    :param zooms: the lowest and the highest level
    """
    entries, known, position, addressed = [], {}, 0, 0
    with open(path, "wb") as file:
        file.write(bytes(ROOT_END))
        for tile, content in tiles:
            addressed += 1
            place = known.get(content) if len(content) < 1000 else None
            if place is None:
                place = position
                file.write(content)
                position += len(content)
                if len(content) < 1000:  # large ones are never equal
                    known[content] = place
            last = entries[-1] if entries else None
            if last and last.offset == place and last.tile + last.run == tile:
                entries[-1] = last._replace(run=last.run + 1)
            else:
                entries.append(Entry(tile, 1, len(content), place))
        root, leaves, size = _directory(entries), b"", 4096
        while HEADER_SIZE + len(root) > ROOT_END:
            parts, leaves = [], b""
            for i in range(0, len(entries), size):
                leaf = _directory(entries[i : i + size])
                parts.append(Entry(entries[i].tile, 0, len(leaf), len(leaves)))
                leaves += leaf
            root = _directory(parts)
            size *= 2
        file.write(leaves)
        text = _compress(json.dumps(metadata, ensure_ascii=False, sort_keys=True).encode())
        file.write(text)
        degrees = [round(value * 1e7) for value in bounds]
        header = Header(
            b"PMTiles", 3, HEADER_SIZE, len(root), ROOT_END + position + len(leaves), len(text), ROOT_END + position,
            len(leaves), ROOT_END, position, addressed, len(entries), len({entry.offset for entry in entries}), 1,
            GZIP, GZIP, VECTOR, *zooms, *degrees, min(8, zooms[1]), (degrees[0] + degrees[2]) // 2,
            (degrees[1] + degrees[3]) // 2)  # fmt: skip
        file.seek(0)
        file.write(struct.pack(HEADER, *header) + root)
