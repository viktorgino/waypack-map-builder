"""Reads Mapbox Vector Tiles, for the checks: https://github.com/mapbox/vector-tile-spec/tree/master/2.1"""

import gzip
import struct
from collections import namedtuple

LINE, AREA = 2, 3
MAX_SIZE = 32 << 20

Feature = namedtuple("Feature", "layer kind tags geometry extent")


def _varint(data, offset):
    value = shift = 0
    while True:
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, offset


def _fields(data):
    offset = 0
    while offset < len(data):
        head, offset = _varint(data, offset)
        wire = head & 7
        if wire == 0:
            value, offset = _varint(data, offset)
        else:
            if wire == 2:
                size, offset = _varint(data, offset)
            elif wire in (1, 5):
                size = 8 if wire == 1 else 4
            else:
                raise ValueError("a tile has an unknown kind of field")
            value = data[offset : offset + size]
            if len(value) != size:
                raise ValueError("a tile ends too early")
            offset += size
        yield head >> 3, value


def _numbers(data):
    ret, offset = [], 0
    while offset < len(data):
        value, offset = _varint(data, offset)
        ret.append(value)
    return ret


def _signed(value):
    return value >> 1 if value % 2 == 0 else -(value >> 1) - 1


def _value(data):
    for number, value in _fields(data):
        if number == 1:
            return value.decode()
        if number in (2, 3):
            return struct.unpack("<f" if number == 2 else "<d", value)[0]
        if number == 6:
            return _signed(value)
        if number == 7:
            return bool(value)
        return value
    return None


def lines(feature):
    """Its lines, rings or points as lists of (x, y) in units of the tile"""
    data, ret = _numbers(feature.geometry), []
    x = y = offset = 0
    while offset < len(data):
        command, count = data[offset] & 7, data[offset] >> 3
        offset += 1
        if command == 7:
            ret[-1].append(ret[-1][0])
            continue
        for _ in range(count):
            x += _signed(data[offset])
            y += _signed(data[offset + 1])
            offset += 2
            if command == 1:
                ret.append([])
            ret[-1].append((x, y))
    return ret


def layers(content):
    """The names of the layers in a tile that is compressed with gzip"""
    return {value.decode() for number, layer in _fields(gzip.decompress(content)) if number == 3
            for number, value in _fields(layer) if number == 1}  # fmt: skip


def features(content):
    """Everything in a tile that is compressed with gzip"""
    data = gzip.decompress(content)
    if len(data) > MAX_SIZE:
        raise ValueError(f"a tile has {len(data)} bytes")
    for number, layer in _fields(data):
        if number != 3:
            continue
        fields = list(_fields(layer))
        name = next(value for number, value in fields if number == 1).decode()
        keys = [value.decode() for number, value in fields if number == 3]
        values = [_value(value) for number, value in fields if number == 4]
        extent = next((value for number, value in fields if number == 5), 4096)
        for number, feature in fields:
            if number != 2:
                continue
            tags, kind, geometry = {}, 0, b""
            for number, value in _fields(feature):
                if number == 2:
                    pairs = _numbers(value)
                    tags = {keys[k]: values[v] for k, v in zip(pairs[::2], pairs[1::2])}
                elif number == 3:
                    kind = value
                elif number == 4:
                    geometry = value
            yield Feature(name, kind, tags, geometry, extent)
