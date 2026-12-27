"""Makes the value `plugs` of a charging station, so that a list can be made of the ones with CCS and 50 kW or more.

Mappers write the power in many ways ("50 kW", "50kW", "50", "50000", "350 kW;40 kW") and some plugs under several
names. "ccs:350,type2:22" is the largest power in kW of each plug that a car can use, always in this order. Without a
number the power isn't known.
"""

import re

# Our name, the ones of OpenStreetMap, and the least and the most power that is possible. Everything else is another
# plug, or somebody has written the number of plugs.
PLUGS = [
    ("ccs", ("type2_combo", "ccs", "tesla_supercharger_ccs"), 10, 1000),
    ("chademo", ("chademo",), 10, 400),
    ("tesla", ("tesla_supercharger",), 10, 250),  # the older ones, only for cars of Tesla
    ("type2", ("type2", "type2_cable"), 2, 50),
    ("type1", ("type1", "type1_cable"), 2, 20),
]
POWER = re.compile(r"([0-9]{1,6})(?:[.,]([0-9]{1,3}))? ?(kw|w)?", re.IGNORECASE)


def power_of(text, least, largest):
    """The largest number of kW in a text, None if one of them can't be read"""
    ret = 0
    for part in text.split(";"):
        found = POWER.fullmatch(part.strip())
        if not found:
            return None
        whole, digits, unit = found.groups()
        value = float(f"{whole}.{digits or 0}")
        # nothing has 1000 kW, but many write "7000" and mean watts
        if (unit or "").lower() == "w" or not unit and value >= 1000:
            value /= 1000
        if not least <= value <= largest:
            return None
        ret = max(ret, value)
    return ret


def plugs_of(details):
    """
    :param details: with the tags `socket:...` of OpenStreetMap
    :return: (the value, or None if there is no plug that we know, the powers that couldn't be read)
    """
    found, unreadable = [], []
    for name, tags, least, largest in PLUGS:
        there, powers = False, []
        for tag in tags:
            count, output = details.get(f"socket:{tag}"), details.get(f"socket:{tag}:output")
            if count in ("no", "0") or not count and not output:
                continue
            there = True
            if output:
                power = power_of(output, least, largest)
                powers.append(power or 0)
                if not power:
                    unreadable.append(f"{tag} {output}")
        if there:
            power = f"{max(powers, default=0):.1f}".removesuffix(".0")
            found.append(name if power == "0" else f"{name}:{power}")
    return ",".join(found) or None, unreadable


def read(value):
    """
    For the checks, in the way of the format.

    :return: {name: power in kW or None}
    :raise ValueError: if the value isn't in the form that plugs_of() writes
    """
    found = [re.fullmatch(r"([a-z0-9]+)(?::([1-9][0-9]{0,3}(?:\.[1-9])?))?", part) for part in value.split(",")]
    names = [part[1] for part in found if part]
    if None in found or names != [name for name, *_ in PLUGS if name in names]:
        raise ValueError(f"{value} isn't a list of plugs")
    return {name: float(part[2]) if part[2] else None for name, part in zip(names, found)}
