"""The packed list of the house numbers of a street, chapter 5 of the format"""

import re

VERSION = 1
STEP = 10  # millionths of a degree, about 1 m

_NUMBER = re.compile(r"(0|[1-9]\d{0,5})([a-zA-Z]?)", re.ASCII)


def _varint(value):
    ret = bytearray()
    while value > 127:
        ret.append(value & 127 | 128)
        value >>= 7
    ret.append(value)
    return bytes(ret)


def _zigzag(value):
    return _varint(value * 2 if value >= 0 else -value * 2 - 1)


def sort_key(house):
    """Numbers first, in their order, then everything else like a text"""
    match = _NUMBER.fullmatch(house[0])
    return (int(match[1]) if match else 10**7, house[0], house[1])


def pack(position, houses, postcodes, calculated=()):
    """
    :param position: of the street
    :param houses: (number, position, postcode or ""), in the order of sort_key()
    :param postcodes: all of the street, an entry has the place of its own in this list
    :param calculated: the numbers whose position is only calculated, without letters
    """
    ret, last = bytearray([VERSION]), 0
    y, x = position[0] // STEP, position[1] // STEP
    for text, place, postcode in houses:
        if match := _NUMBER.fullmatch(text):
            number = int(match[1])
            if text in calculated and match[2]:
                raise ValueError(f"{text} can't be a calculated number, the format has none with letters")
            ret += _varint((number - last) << 2 | (2 if text in calculated else bool(match[2]))) + match[2].encode()
            last = number
        else:
            # not in the middle of a character
            data = text.encode()[:255].decode(errors="ignore").encode()
            ret += _varint(3) + bytes([len(data)]) + data
        new_y, new_x = place[0] // STEP, place[1] // STEP
        ret += _zigzag(new_y - y) + _zigzag(new_x - x)
        y, x = new_y, new_x
        ret += _varint(postcodes.index(postcode) + 1 if postcode else 0)
    return bytes(ret)


def unpack(data, position, postcodes):
    """
    The entries as (number, position, postcode, whether the position is only calculated). Raises an error if something
    is wrong with the list.
    """
    offset, last, ret = 1, 0, []
    y, x = position[0] // STEP, position[1] // STEP
    if data[0] != VERSION:
        raise ValueError("another version")

    def varint():
        nonlocal offset
        value = shift = 0
        while True:
            byte = data[offset]
            offset += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value

    def zigzag():
        value = varint()
        return value >> 1 if value % 2 == 0 else -(value >> 1) - 1

    while offset < len(data):
        head = varint()
        if head & 3 == 3:
            length = data[offset]
            text = data[offset + 1 : offset + 1 + length].decode()
            offset += 1 + length
        else:
            last += head >> 2
            text = str(last)
            if head & 3 == 1:
                text += chr(data[offset])
                offset += 1
        y += zigzag()
        x += zigzag()
        postcode = varint()
        ret.append((text, (y * STEP, x * STEP), postcodes[postcode - 1] if postcode else "", head & 3 == 2))
    return ret
