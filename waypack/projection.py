"""Distances on the map. Positions are pairs (latitude, longitude) in millionths of a degree, like in the format.

Whatever has to be compared is put into the Mercator projection, because a circle stays a circle there. A distance in it
is as many times too long as cosine(latitude) says, so it is right after it was multiplied with that.
"""

import math

import numpy

EARTH_RADIUS = 6_371_000
METRES_PER_DEGREE = EARTH_RADIUS * math.pi / 180


def cosine(degrees):
    return math.cos(math.radians(degrees))


def scale(position):
    """How many metres one metre of the projection is at a position"""
    return cosine(position[0] / 1e6)


def project(position):
    lat, lng = position
    return (
        EARTH_RADIUS * math.radians(lng / 1e6),
        EARTH_RADIUS * math.log(math.tan(math.pi / 4 + math.radians(lat / 1e6) / 2)),
    )


def project_line(line):
    """A line of extract.py (latitude, longitude, latitude, ...) as an array with the columns x and y"""
    values = numpy.frombuffer(line, dtype=numpy.int32).reshape(-1, 2) / 1e6
    lat, lng = numpy.radians(values[:, 0]), numpy.radians(values[:, 1])
    return numpy.column_stack((EARTH_RADIUS * lng, EARTH_RADIUS * numpy.log(numpy.tan(math.pi / 4 + lat / 2))))


def unproject(x, y):
    lat = math.degrees(2 * math.atan(math.exp(y / EARTH_RADIUS)) - math.pi / 2)
    return round(lat * 1e6), round(math.degrees(x / EARTH_RADIUS) * 1e6)


def metres(a, b):
    dx = (a[1] - b[1]) * cosine((a[0] + b[0]) / 2e6)
    return math.hypot(a[0] - b[0], dx) * METRES_PER_DEGREE / 1e6


def tile_box(z, x, y):
    """West, south, east and north of a tile in degrees"""
    north, south = (math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * line / 2**z)))) for line in (y, y + 1))
    return x / 2**z * 360 - 180, south, (x + 1) / 2**z * 360 - 180, north


def position_in(tile, x, y, extent):
    """A point of a tile in millionths of a degree"""
    z, column, line = tile
    lng = (column + x / extent) / 2**z * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (line + y / extent) / 2**z))))
    return round(lat * 1e6), round(lng * 1e6)
