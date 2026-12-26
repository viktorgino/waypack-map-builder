"""Reads the value `hours` of the search index in the way of Navit, chapter 5 of the format. Only the checks need it.

It has nothing in common with hours.py, which writes these values, so a mistake there isn't made twice.
"""

import datetime
import re

DAY = 24 * 60
WEEK = 7 * DAY
MAX_TEXT, MAX_SEASONS, MAX_RANGES = 4000, 50, 400
NUMBER = "(0|[1-9][0-9]{0,4})"


def read(value):
    """
    :return: [(first day as (month, day), last day, [(begin, end)] in minutes since Monday 0:00)]
    :raise ValueError: if Navit wouldn't read it
    """
    if len(value) > MAX_TEXT:
        raise ValueError("too long")
    parts = value.removesuffix("!").split("|")
    if len(parts) > MAX_SEASONS:
        raise ValueError("too many seasons")
    return [season(part, i == 0) for i, part in enumerate(parts)]


def season(text, is_first):
    first, last = (1, 1), (12, 31)
    dates = re.match("([0-9]{2})([0-9]{2})-([0-9]{2})([0-9]{2}):", text)
    if dates:
        numbers = list(map(int, dates.groups()))
        first, last = tuple(numbers[:2]), tuple(numbers[2:])
        for month, day in (first, last):
            datetime.date(2000, month, day)  # a leap year. It raises a ValueError for a day that doesn't exist.
        text = text[dates.end() :]
    elif not is_first:
        raise ValueError("only the first part can be without dates")
    ranges = []
    for part in text.split(",") if text or not dates else ():
        numbers = re.fullmatch(f"{NUMBER}-{NUMBER}", part)
        if not numbers:
            raise ValueError(f"{part} isn't a range")
        begin, end = map(int, numbers.groups())
        if not (begin < WEEK and begin < end <= begin + WEEK):
            raise ValueError(f"{part} isn't in the week")
        ranges.append((begin, end))
    if len(ranges) > MAX_RANGES:
        raise ValueError("too many ranges")
    return first, last, joined(ranges)


def joined(ranges):
    """What touches is one range, also over the end of the week"""
    ret = []
    for begin, end in sorted(ranges):
        if ret and begin <= ret[-1][1]:
            ret[-1] = ret[-1][0], max(ret[-1][1], end)
        else:
            ret.append((begin, end))
    while len(ret) > 1 and ret[-1][1] >= ret[0][0] + WEEK:
        ret[-1] = ret[-1][0], max(ret[-1][1], ret[0][1] + WEEK)
        del ret[0]
    return [(0, WEEK)] if ret and ret[-1][1] - ret[-1][0] >= WEEK else ret


def times_of(seasons, date):
    """What begins on a day, in minutes since its midnight. Only what is longer than a day is cut at midnight."""
    now = date.month, date.day
    for first, last, ranges in reversed(seasons):
        if first <= now <= last if first <= last else now >= first or now <= last:
            break
    else:
        return []
    start, ret = date.weekday() * DAY, []
    for begin, end in ranges:
        if end - begin <= DAY:
            if start <= begin < start + DAY:
                ret.append((begin - start, end - start))
        else:
            for day in (start, start + WEEK):  # it can go on in the next week
                if max(begin, day) < min(end, day + DAY):
                    ret.append((max(begin, day) - day, min(end, day + DAY) - day))
    return ret


def is_open(value, moment):
    """:param moment: a datetime, by the clock of the place"""
    seasons, minute = read(value), moment.hour * 60 + moment.minute
    yesterday = moment.date() - datetime.timedelta(1)
    return any(begin <= minute < end for begin, end in times_of(seasons, moment.date())) or any(
        minute + DAY < end for _, end in times_of(seasons, yesterday)
    )
