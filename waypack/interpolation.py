"""House numbers that OpenStreetMap doesn't have one by one, but only as a line between two known ones

A mapper draws such a line along the houses: number 10 is at one end, number 20 at the other, and the line says that the
even ones are between them. Each part of the line between two numbers is looked at alone. Only what is certain is
taken, a missing number is better than a wrong one: Navit then says that it doesn't have it.
"""

from collections import Counter

from waypack.projection import metres

STEPS = {"all": 1, "even": 2, "odd": 2}
# metres. 99.9 % of all lines in Great Britain are shorter, and the others go around a park or across a town.
LONGEST = 500
# Metres for each number. A terraced house has 4 to 6. With less somebody has mixed up the numbers of two streets or of
# flats, with more there are other streets between them.
NARROWEST, WIDEST = 1, 40


def step_of(value, first, last):
    """The difference between two numbers of the line, or None if the numbers at its ends don't fit"""
    step = STEPS.get(value) or (int(value) if value.isascii() and value.isdigit() else 0)
    if not step or (last - first) % step or value == "even" and first % 2 or value == "odd" and not first % 2:
        return None
    return step


def between(line, step, first, last):
    """[(number, position)] at equal distances along a line of positions"""
    lengths = [metres(a, b) for a, b in zip(line, line[1:])]
    total, count = sum(lengths), abs(last - first) // step
    if count < 2 or total > LONGEST or not NARROWEST <= total / count <= WIDEST:
        return []
    ret, part, start = [], 0, 0.0
    for i in range(1, count):
        wanted = total * i / count
        while start + lengths[part] < wanted and part < len(lengths) - 1:
            start += lengths[part]
            part += 1
        share = (wanted - start) / lengths[part] if lengths[part] else 0
        (y, x), (to_y, to_x) = line[part], line[part + 1]
        number = first + i * step * (1 if last > first else -1)
        ret.append((number, (round(y + (to_y - y) * share), round(x + (to_x - x) * share))))
    return ret


def calculate(number_lines, houses):
    """
    :param number_lines: from extract.py, (way, kind, street, [(node, latitude, longitude)])
    :param houses: from extract.py. The ones without a street get the one of their line here.
    :return: [(number, position, postcode or None, street or place)]
    """
    wanted = {node for _, _, _, nodes in number_lines for node, _, _ in nodes}
    ends = {house[1]: i for i, house in enumerate(houses) if house[0] == "n" and house[1] in wanted and house[2]}
    ret, why = [], Counter()
    for _, value, street, nodes in sorted(number_lines):
        known = [(i, ends[node]) for i, (node, _, _) in enumerate(nodes) if node in ends]
        for _, end in known:
            if street and not houses[end][3] and not houses[end][4]:
                houses[end] = (*houses[end][:3], street, *houses[end][4:])
        if len(known) < 2:
            why["without two numbers"] += 1
        for (i, a), (j, b) in zip(known, known[1:]):
            a, b = houses[a], houses[b]
            numbers = [house[2].strip() for house in (a, b)]
            names = [house[3] or house[4] for house in (a, b)]
            if not all(number.isascii() and number.isdigit() for number in numbers):
                why["with letters"] += 1
                continue
            first, last = map(int, numbers)
            step = step_of(value.strip().lower(), first, last)
            if not step:
                why["numbers that don't fit"] += 1
            elif not names[0] or names[0] != names[1]:
                why["two streets or none"] += 1
            else:
                found = between([node[1:] for node in nodes[i : j + 1]], step, first, last)
                why["nothing between" if abs(last - first) <= step else "taken" if found else "too long or too narrow"] += 1
                postcode = a[6] if a[6] == b[6] else None
                ret += [(str(number), position, postcode, names[0]) for number, position in found]
    print(f"lines of house numbers: {len(number_lines)}, their parts: {dict(why.most_common())}")
    return ret
