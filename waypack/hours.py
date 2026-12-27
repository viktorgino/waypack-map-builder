"""Makes the value `hours` of the search index out of the text `opening_hours` of OpenStreetMap, chapter 5 of the format.

    python3 -m waypack.hours <date of the data, YYYYMMDD> < texts > results

Reads one line of JSON for each text, with whether it is a kind of place that is often open after midnight:
["Mo,Tu 09:00-17:00; PH off", false]. Writes one line for each: ["540-1020,1980-2460!", ""], or [null, "why not"].
KOpeningHours reads the text and repairs what mappers often write in another way. Then this file makes the ranges of a
week and the seasons from its rules, without asking what is open at which moment, so the result has nothing of the day
of the build in it.

Nothing is guessed. A rule for a part of the days that the format can't say, like public holidays, is left out, and the
"!" at the end of the value says so. If that would be too much, or if the text can mean several things, there is no
value: a shop that seems to be open and isn't is worse than one that says nothing.

The texts come from strangers. The program ends if one of them needs too much time or memory, and evaluate() below, the
other side of the two pipes, goes on with the next one. Only the time of the processor counts, so the map doesn't depend
on what else the computer has to do.
"""

import datetime
import itertools
import json
import os
import re
import resource
import signal
import subprocess
import sys
import tempfile
import threading
from collections import Counter

# No value of OpenStreetMap is longer
MAX_TEXT = 255
SECONDS = 1  # of the processor for one text. All 46,000 different ones of England together need 9 to 20.
MEMORY = 1 << 30
MAX_KILLED = 400  # each text can do it twice
INTERVAL = 10  # seconds of a clock, how often somebody looks whether there are new results
MAX_INTERVALS = 60  # without any
# The limits of the reader in Navit
MAX_VALUE, MAX_SEASONS, MAX_RANGES = 4000, 50, 400

COMMAND = ["-m", "waypack.hours"]

DAY = 24 * 60
WEEK = 7 * DAY
DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_DAYS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
YEAR_DAYS = [(month + 1, day + 1) for month, days in enumerate(MONTH_DAYS) for day in range(days)]
LATEST = 6 * 60  # no place that opens in the morning closes later than that on the next day
YEAR_DAY = {date: number for number, date in enumerate(YEAR_DAYS)}

# A rule for some of the days that it names, like the first Saturday of a month, is only left out if it is for less than
# a third of them. Otherwise nobody knows what is right on such a day. The same part of all days may be unknown, and seem
# to be closed. That's mostly true for "by appointment", but never for "from 10:00 to sunset".
SOME = 1 / 3
OPEN_FOR_SURE, FEW = ("sun", "open end", "no times"), 1 / 20
ALL_DAYS = frozenset(range(7))


class Unclear(Exception):
    """Why a text has no value"""


# ---------------------------------------------------------------------------------------------------------------------
# From the text to rules. KOpeningHours writes all texts in one way, which is much simpler than what it reads.


class Rule:
    def __init__(self, kind):
        self.kind = kind  # "" for a normal one that replaces what was said before, "," for a further one, "||"
        self.dates = None  # the days of the year that it is for, None for all
        self.days = [(ALL_DAYS, frozenset())]  # days of the week, and the conditions that have to be fulfilled then
        self.parts = {}  # the conditions, and for which part of these days they are fulfilled
        self.times = [(0, DAY)]  # minutes since midnight, only the ones that are sure
        self.all_day = True
        self.state = "open"  # or "closed" or "unknown"
        self.has_comment = False
        self.is_word = False  # it only says "open", without days of the week, times or a comment
        self.why = None  # why its times aren't sure
        self.differs = False  # something of it isn't said by the value

    def take_days_of(self, other):
        self.dates, self.days, self.parts = other.dates, other.days, other.parts

    def is_for_normal_days(self):
        return any(not needed for _, needed in self.days)

    def is_only_for(self, date, weekday, case):
        """Whether it is for this day because some conditions are fulfilled"""
        return (self.dates is None or date in self.dates) and any(
            weekday in days and needed and needed <= case for days, needed in self.days
        )

    def is_for(self, date, weekday, fulfilled):
        return (self.dates is None or date in self.dates) and any(
            weekday in days and conditions <= fulfilled for days, conditions in self.days
        )


class Reader:
    """Reads a rule from its beginning to its end"""

    def __init__(self, text):
        self.text, self.at, self.last = text, 0, None

    def take(self, pattern):
        self.last = re.compile(pattern).match(self.text, self.at)
        if self.last:
            self.at = self.last.end()
        return self.last

    def list(self, read):
        """What `read` finds, with commas between"""
        ret = [read()]
        while self.take(","):
            ret.append(read())
        self.take(" ")
        return ret


def easter(year):
    """The Sunday, by the rule of Gauss and Butcher for the Gregorian calendar"""
    a, (b, c) = year % 19, divmod(year, 100)
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    month, day = divmod(h + e - 7 * ((a + 11 * h + 22 * e) // 451) + 114, 31)
    return datetime.date(year, month, day + 1)


class Dates:
    """Reads the days of the year that a rule is for"""

    def __init__(self, reader, today):
        self._reader, self._today = reader, today
        self._month = None  # of the date before, it isn't repeated in "Dec 25,26"
        self.moves = False  # one of them is another day in each year
        self.soon = set()  # the ones of certain years that are over in a year from now

    def _date(self, is_month=False):
        """
        (year or None, month or None, day or None, what moves it or None)

        :param is_month: whether it can't be more than a month, because it is the end of a range of months
        """
        take, month = self._reader.take, self._month
        year = int(self._reader.last[0]) if take(r"\d{4}(?!\d|:\d)") else None
        if year:
            take(" ")
        if take("easter"):
            month, day, moved = None, None, lambda year: easter(year)
        elif take("|".join(MONTHS)):
            month, moved = MONTHS.index(self._reader.last[0]) + 1, None
            day = int(self._reader.last[1]) if take(r" (\d\d)(?!\d|:\d)") else None
        elif month and not year and take(r"\d\d(?!\d|:\d)"):
            day, moved = int(self._reader.last[0]), None
        elif year:
            return year, None, None, None
        else:
            raise Unclear("not understood")
        # "Apr-Oct Su[1]" is the first Sunday of each of these months, not the time from April until a Sunday
        if not is_month and take(rf" ({'|'.join(DAYS)})\[(-?\d)\]"):
            if moved or day:
                raise Unclear("not understood")
            weekday, count = DAYS.index(self._reader.last[1]), int(self._reader.last[2])
            moved = lambda year, month=month: weekday_of_month(year, month, weekday, count)  # noqa: E731
        if take(r" ([+-]\d{1,3}) days?"):
            days, start = datetime.timedelta(int(self._reader.last[1])), moved
            if not start and not day:
                raise Unclear("not understood")
            moved = lambda year: (start(year) if start else datetime.date(year, month, day)) + days  # noqa: E731
        if day and day > MONTH_DAYS[month - 1]:
            raise Unclear("no such day")
        self._month = month
        return year, month, day, moved

    def _coming(self, first, last):
        """
        The days of the year between two dates of which at least one moves, as they are in the year that begins with the
        date of the data, or later if there are none in it. Both are looked for together: on the Saturday before Easter
        the next Good Friday is the one of another year than the next Easter Monday.
        """

        def in_year(year, date, is_end):
            _, month, day, moved = date
            if moved:
                return moved(year)
            # "Feb 29" is the 28th in most years
            return datetime.date(year, month, min(day or 31 * is_end or 1, days_of(year, month)))

        self.moves = True
        today = self._today
        until = in_year(today.year + 1, (None, today.month, today.day, None), False) - datetime.timedelta(1)
        ret = set()
        for year in range(today.year - 1, today.year + 4):
            try:
                begin, end = in_year(year, first, False), in_year(year, last, True)
                if end < begin:
                    end = in_year(year + 1, last, True)
            except Unclear:
                continue  # there isn't a fifth Sunday in May each year
            ret |= days_between(max(begin, today), min(end, until) if ret else end)
        if not ret:
            raise Unclear("no such day")
        return ret

    def read(self):
        """(set of days of the year, whether it is only in some years, which are the ones to come)"""
        first = self._date()
        if first[1:] == (None, None, None) and self._reader.take(r"\+|/\d+"):
            if self._reader.last[0] != "+":
                raise Unclear("only some days")
            return self._in_years(first, None)
        last = self._date(is_month=first[2:] == (None, None)) if self._reader.take("-") else first
        if first[0] or last[0]:
            return self._in_years(first, last)
        if first[3] or last[3]:
            return self._coming(first, last), False
        begin, end = (first[1], first[2] or 1), (last[1], last[2] or MONTH_DAYS[last[1] - 1])
        if end == (2, 28) and begin != end:
            end = 2, 29  # "Nov 01-Feb 28" is until the end of the winter, nobody thinks of the leap years
        begin, end = YEAR_DAY[begin], YEAR_DAY[end]
        if begin <= end:
            return set(range(begin, end + 1)), False
        return set(range(begin, len(YEAR_DAYS))) | set(range(end + 1)), False

    def _in_years(self, first, last):
        def exactly(date, is_end):
            year, month, day, moved = date
            if moved:
                return moved(year)
            month = month or (12 if is_end else 1)
            return datetime.date(year, month, day or (days_of(year, month) if is_end else 1))

        try:
            begin = exactly(first, False)
            if last is None:
                # from this year on
                return set(range(len(YEAR_DAYS))), begin > self._today
            # the year of the first date is the one of the second as well
            end = exactly((last[0] or first[0], *last[1:]), True)
        except (ValueError, TypeError):
            raise Unclear("no such day") from None
        if end < begin:
            raise Unclear("no such day")
        if end < self._today:
            return set(), False
        dates = days_between(max(begin, self._today), end)
        if (end - self._today).days < 365:
            self.soon |= dates
        return dates, True


def days_between(begin, end):
    """The days of the year from one date to another one"""
    count = min((end - begin).days + 1, len(YEAR_DAYS))
    ret = {YEAR_DAY[date.month, date.day] for date in (begin + datetime.timedelta(i) for i in range(count))}
    leap_day = YEAR_DAY[2, 29]
    return ret | {leap_day} if {leap_day - 1, leap_day + 1} <= ret else ret


def days_of(year, month):
    return (datetime.date(year + month // 12, month % 12 + 1, 1) - datetime.timedelta(1)).day


def weekday_of_month(year, month, weekday, count):
    """The first one if the count is 1, the last one if it is -1"""
    if count > 0:
        first = datetime.date(year, month, 1)
        ret = first + datetime.timedelta((weekday - first.weekday()) % 7 + 7 * (count - 1))
    else:
        last = datetime.date(year, month, days_of(year, month))
        ret = last - datetime.timedelta((last.weekday() - weekday) % 7 + 7 * (-count - 1))
    if ret.month != month:
        raise Unclear("no such day")
    return ret


def read_days(reader, rule):
    name = "|".join(DAYS)

    def one():
        if reader.take("(PH|SH)( [+-]\\d+ days?)?"):
            return None, reader.last[0]
        if not reader.take(f"({name})(?:-({name}))?"):
            raise Unclear("not understood")
        first = DAYS.index(reader.last[1])
        last = DAYS.index(reader.last[2]) if reader.last[2] else first
        days = {(first + i) % 7 for i in range((last - first) % 7 + 1)}
        if not reader.take(r"\[([-\d,]+)\](?: ([+-]\d+) days?)?"):
            return days, None
        counts, offset = reader.last[1], int(reader.last[2] or 0)
        weeks = {week for part in counts.split(",") for week in weeks_of_month(part)}
        # each of the first four is there 12 times in a year
        return {(day + offset) % 7 for day in days}, (f"[{counts}]{offset}", 12 * len(weeks) / 52)

    rule.days = []
    found, both = reader.list(one), []
    if reader.take(f"(?={name})") and all(days is None for days, _ in found):
        both = [days for days, _ in reader.list(one)]  # "PH Mo-Fr" are the holidays from Monday to Friday
        if None in both:
            raise Unclear("not understood")
    for days, condition in found:
        if days is None:
            # the day after a holiday is a condition of its own
            rule.parts[condition] = 0
            rule.days += [(days, frozenset([condition])) for days in both or [ALL_DAYS]]
        else:
            rule.parts |= [condition] if condition else []
            rule.days.append((days, frozenset(condition[:1] if condition else ())))


def weeks_of_month(part):
    found = re.fullmatch(r"(-?\d)(?:-(\d))?", part)
    if not found:
        raise Unclear("no such day")  # "Sa[48]"
    first, last = found.groups()
    return range(int(first), int(last or first) + 1)


def read_times(reader, rule):
    clock, sun = r"(\d\d):(\d\d)", r"\(?(?:dawn|sunrise|sunset|dusk)(?:[+-]\d\d:\d\d\))?"

    def one():
        if not reader.take(rf"(?:{clock}|{sun})(?:-(?:{clock}|{sun}))?(\+)?(/[\d:]+)?"):
            raise Unclear("not understood")
        hour, minute, end_hour, end_minute, more, interval = reader.last.groups()
        text = reader.last[0]
        if interval:
            raise Unclear("points in time")
        if re.search(sun, text):
            rule.why = "sun"
            return None
        begin = int(hour) * 60 + int(minute)
        if end_hour is None:
            if not more:
                raise Unclear("points in time")
            rule.why = "open end"
            return None
        end = int(end_hour) * 60 + int(end_minute)
        # "17:00+" isn't a time, but until 17:00 it is sure
        rule.differs |= bool(more)
        end = end if end > begin else end + DAY
        if begin >= DAY or end > 2 * DAY or end - begin > DAY:
            raise Unclear("not understood")  # "10:00-50:00"
        return begin, end

    times = sorted({time for time in reader.list(one) if time})
    if any(b[0] < a[1] for a, b in itertools.pairwise(times)):
        # "Sa 09:00-18:00; 10:00-16:00": somebody has forgotten to write Su
        raise Unclear("contradiction")
    rule.times, rule.all_day = times, False


def read_rule(kind, text, today):
    """`text` has a \\1 where a comment was"""
    reader, rule = Reader(text), Rule(kind)
    always, condition, coming = bool(reader.take("24/7 ?")), None, None
    if reader.take(rf"(?=\d{{4}}(?!\d|:\d)|easter|{'|'.join(MONTHS)})"):
        dates, rule.dates = Dates(reader, today), set()
        found = reader.list(dates.read)
        some = [days for days, in_some_years in found if in_some_years]
        rule.dates = set().union(*(days for days, _ in found))
        if some:
            condition = f"years {text}", len(set().union(*some)) / len(YEAR_DAYS)
            if set().union(*some) <= dates.soon:
                condition, coming = None, condition
        rule.differs |= dates.moves
    if reader.take(r"week (\d\d)(?:-(\d\d))?(?:/(\d+))?((?:,\d\d(?:-\d\d)?(?:/\d+)?)*) ?"):
        first, last, step, more = reader.last.groups()
        # "44-12" goes over New Year. The weeks of a list are only counted roughly.
        count = ((int(last or first) - int(first)) % 53 + 1) / max(int(step or 1), 1) + 53 * bool(more)
        condition = f"week {text}", count / 52
    has_days = rule.dates is not None or condition is not None
    if reader.take("\1:"):
        rule.state, rule.why = "unknown", "comment"  # "summer": it doesn't say when that is
    reader.take(": ?")
    has_weekdays = bool(reader.take(f"(?={'|'.join(DAYS)}|PH|SH)"))
    if has_weekdays:
        read_days(reader, rule)
    if reader.take(r"(?=[\d(]|dawn|sun|dusk)"):
        read_times(reader, rule)
    state = reader.last[1] if reader.take("(open|closed|off|unknown) ?") else None
    comment = rule.has_comment = bool(reader.take("\1"))
    if reader.at != len(text):
        raise Unclear("not understood")
    if state in ("closed", "off"):
        rule.state = "closed"
    if coming:
        # Closed from December 24 to January 4 of this winter: it is set like Easter, for the next time. A place that is
        # only open for a summer would seem to be open in each one.
        if rule.state == "closed" or coming[1] <= SOME:
            rule.differs = True
        else:
            condition = coming
    if condition:
        rule.parts |= [condition]
        rule.days = [(days, others | {condition[0]}) for days, others in rule.days]
    if state == "unknown" or comment and not state or state == "open" and comment and rule.all_day and not always:
        rule.state, rule.why = "unknown", "comment"
    elif state:
        # what the comment says isn't in the value
        rule.differs |= comment
        rule.is_word = state == "open" and rule.all_day and not always and not has_weekdays
    if rule.state == "open" and rule.all_day and not always and not rule.is_word:
        # "Mo-Fr" or "Mo-Fr open" would be day and night, but nearly nobody means that
        rule.times, rule.why = [], rule.why or "no times"
    return rule, has_days or has_weekdays


def read_rules(text, today):
    """`text` is what KOpeningHours has made of it"""
    text = re.sub('"[^"]*"', "\1", text)
    parts = re.split(r"(; |, | \|\| )", text)
    kinds = [""] + [separator.strip().replace(";", "") for separator in parts[1::2]]
    rules = []
    for kind, part in zip(kinds, parts[::2]):
        rule, has_days = read_rule(kind, part, today)
        if kind == "," and not has_days and not rule.all_day:
            # 'Mo-Fr 09:00-12:00, 14:00-16:00 "by appointment"' doesn't mean that it is open on Sunday afternoon
            rule.take_days_of(rules[-1])
        rules.append(rule)
    if any(rule.state == "open" and rule.times and not rule.all_day for rule in rules):
        # "Oct-Mar 10:00-16:00; Apr-Sep open" isn't about the nights either
        for rule in rules:
            if rule.is_word:
                rule.times, rule.why = [], "no times"
    return rules


# ---------------------------------------------------------------------------------------------------------------------
# From the rules to the value


def without(times, others):
    """The times that aren't in others"""
    for begin, end in others:
        times = [part for a, b in times for part in ((a, min(b, begin)), (max(a, end), b)) if part[0] < part[1]]
    return times


class Day:
    """What the rules say about a day. The later ones count more."""

    def __init__(self, rules, date, weekday, fulfilled=frozenset()):
        """:param fulfilled: the conditions that are"""
        self.times = []
        self.why = None  # why they aren't known
        self.is_closed = False  # a rule says so
        self.differs = False  # something was left out
        self.is_unclear = False  # a further rule says less than one before it
        for rule in rules:
            if rule.is_for(date, weekday, fulfilled):
                self._add(rule)
        self.times.sort()

    def _add(self, rule):
        if rule.state == "closed":
            if rule.kind == "||":
                # "Mo-Fr 09:00-17:00 || off" is closed when nothing else is said
                self.is_closed |= not (self.times or self.why)
            elif rule.all_day:
                self.times, self.why, self.is_closed = [], None, True
            else:
                self.times, self.why = without(self.times, rule.times), rule.why or self.why
        elif rule.kind == "||":
            # for the times that the others say nothing about
            if rule.state == "unknown":
                self.differs = True
            elif not self.is_closed:
                self._open(rule)
        else:
            if rule.kind == "":
                self.times, self.why, self.differs = [], None, False
            self.is_closed = False
            if rule.state == "open":
                self._open(rule)
            else:
                # Next to times that are sure it is only left out, like "17:00-19:00 by appointment"
                self.times = [] if rule.all_day else without(self.times, rule.times)
                self.why, self.differs = self.why if self.times else rule.why, True
        self.differs |= rule.differs

    def _open(self, rule):
        added = without(rule.times, self.times)
        if rule.kind == "," and added != rule.times and without(self.times, rule.times):
            # "Mo-Sa 09:00-17:30, Sa 09:00-12:30": the comma adds something to the time before, but whoever writes this
            # means that it is shorter on Saturday. It is another thing if a comment says what the second time is.
            self.is_unclear |= not rule.has_comment
        self.times += added
        if self.why == "comment" and rule.times and not rule.why:
            self.why = None  # 'Su 10:30-11:00 "only for looking", 11:00-17:00', the comment is only left out
        self.why = self.why or rule.why


def join(ranges):
    """The ranges of a week as Navit reads them: what touches is one, also over the end of the week"""
    ret = []
    for begin, end in sorted(ranges):
        if ret and begin <= ret[-1][1]:
            ret[-1][1] = max(ret[-1][1], end)
        else:
            ret.append([begin, end])
    while len(ret) > 1 and ret[-1][1] >= ret[0][0] + WEEK:
        ret[-1][1] = max(ret[-1][1], ret[0][1] + WEEK)
        ret.pop(0)
    if ret and ret[-1][1] - ret[-1][0] >= WEEK:
        ret = [[0, WEEK]]
    if len(ret) > MAX_RANGES:
        raise Unclear("too long")
    return ret


def seasons_of(weeks):
    """`weeks`: [(first day of the year, day after the last one, ranges of the week)]"""
    length = Counter()
    for begin, end, ranges in weeks:
        length[ranges] += end - begin
    if len(length) == 1:
        return [weeks[0][2] or "0101-1231:"]
    normal = max(length, key=length.get)  # the first one if there are several
    seasons = []
    for begin, end, ranges in weeks:
        if ranges == normal:
            continue
        if seasons and seasons[-1][1] == begin and seasons[-1][2] == ranges:
            seasons[-1][1] = end
        else:
            seasons.append([begin, end, ranges])
    if len(seasons) > 1 and seasons[0][0] == 0 and seasons[-1][1] == len(YEAR_DAYS) and seasons[0][2] == seasons[-1][2]:
        seasons[-1][1] = seasons.pop(0)[1]  # over the end of the year
    date = lambda day: "{:02}{:02}".format(*YEAR_DAYS[day])  # noqa: E731
    # days that are in no season are closed
    return ([normal] if normal else []) + [f"{date(a)}-{date(b - 1)}:{ranges}" for a, b, ranges in seasons]


def has_12_hour_clock(rules, until_late):
    """
    "09:00-05:00" is a shop that closes at 17:00, but for a bar it can be true. "12:00-10:30" is never true, and
    "17:00-09:00" is only true for few places. Most of them open at 9:00.

    :param until_late: whether it is a kind of place that is often open after midnight
    """
    for begin, end in (time for rule in rules if rule.state != "closed" for time in rule.times):
        closes = end - DAY
        makes_sense = end - DAY // 2 > begin  # with 12 hours less
        if until_late:
            if closes > LATEST and makes_sense and end - begin >= 17 * 60:
                return True
        elif closes > LATEST or closes >= 60 and makes_sense:
            return True
    return False


def has_forgotten_season(rules):
    """
    "Apr-Sep Mo-Fr 10:00-18:00; Sa 10:00-16:00": the last rule is for the whole year and replaces the ones before it, but
    nearly everybody who writes this means April to September. It is the same with "Dec 25 off" before the normal hours.
    """
    has_dates = False
    for rule in rules:
        if rule.kind != "||":
            has_dates |= rule.dates is not None
            if has_dates and rule.dates is None and rule.state == "open" and rule.is_for_normal_days():
                return True
    return False


def has_lost_night(rules, late):
    """
    "Mo-Th 10:00-24:00; Tu-Fr 00:00-00:30": the second rule is for the end of the nights, but it replaces the first one,
    and Tuesday to Thursday would be closed at daytime.

    :param late: how long after midnight a rule goes on
    """
    before = set()
    for rule in rules:
        if rule.state == "open" and rule.times:
            days = {day for days, _ in rule.days for day in days}
            if rule.kind == "" and rule.times[-1][1] <= LATEST and (late or days & before):
                return True
            before |= days
    return False


def without_later(rules, date, weekday, case):
    """
    "PH off; Mo-Fr 09:00-17:00": the second rule replaces the first one, but it isn't what the mapper means.

    :param case: conditions that are fulfilled on some days, like PH
    :return: the rules without the ones for normal days that are after the last one for this case
    """
    last = max((i for i, rule in enumerate(rules) if rule.is_only_for(date, weekday, case)), default=len(rules))
    # a few days of the year, like Christmas, count more than any holiday
    return [rule for i, rule in enumerate(rules) if i <= last or rule.dates and len(rule.dates) <= 31]


def value_of(rules, until_late, has_zeros=False):
    """:param has_zeros: whether "00:00-00:00" is written somewhere"""
    count = len(rules)
    rules = [rule for rule in rules if rule.dates != set()]  # without the ones for years that are over
    if len(rules) < count and all(rule.state == "closed" for rule in rules):
        raise Unclear("past years")
    late = max([0, *(end - DAY for rule in rules if rule.state == "open" for _, end in rule.times)])
    closed = [time for rule in rules if rule.state == "closed" and not rule.all_day for time in rule.times]
    if any(begin < late or end > DAY for begin, end in closed):
        # "Fr 18:00-02:00; Sa 00:00-02:00 off" is about hours of the day before, "24/7; 20:00-06:00 off" of the next one
        raise Unclear("contradiction")
    if has_12_hour_clock(rules, until_late):
        raise Unclear("12-hour clock")
    if has_forgotten_season(rules) or has_lost_night(rules, late):
        raise Unclear("contradiction")
    parts = dict(part for rule in rules for part in rule.parts.items())
    cases = {conditions for rule in rules for _, conditions in rule.days if conditions}
    # between two of these all days of the year are the same
    borders = {0, len(YEAR_DAYS)}
    for rule in rules:
        if rule.dates is not None:
            borders |= {day for day in range(1, len(YEAR_DAYS)) if (day in rule.dates) != (day - 1 in rule.dates)}

    weeks, known, unknown, differs = [], 0, Counter(), False
    for begin, end in itertools.pairwise(sorted(borders)):
        ranges = []
        for weekday in range(7):
            day = Day(rules, begin, weekday)
            if day.is_unclear:
                raise Unclear("contradiction")
            why, differs = day.why, differs or day.differs
            for case in cases:
                others = [
                    Day(some, begin, weekday, case) for some in (rules, without_later(rules, begin, weekday, case))
                ]
                if any((other.times, other.why) != (day.times, day.why) or other.is_unclear for other in others):
                    differs = True
                    if min(parts[condition] for condition in case) > SOME:
                        why = "only some days"
            if why:
                unknown[why] += end - begin
            elif day.times:
                known += end - begin
                ranges += [((weekday * DAY + a) % WEEK, b - a) for a, b in day.times]
        ranges = join([(begin, begin + length) for begin, length in ranges])
        if has_zeros and any(a % DAY == 0 and b - a in (DAY, 2 * DAY) for a, b in ranges):
            # "Mo-Sa 09:00-17:00; Su 00:00-00:00" is closed on Sunday
            raise Unclear("contradiction")
        weeks.append((begin, end, ",".join(f"{a}-{b}" for a, b in ranges)))
    days = known + unknown.total()
    if unknown.total() > SOME * days or sum(unknown[why] for why in OPEN_FOR_SURE) > FEW * days:
        raise Unclear(unknown.most_common(1)[0][0])
    if not known:
        if any(rule.state == "open" and rule.times and rule.is_for_normal_days() for rule in rules):
            # "Mo-Fr 09:00-17:00; Sa 09:00-12:00; off": the last rule is for the other times, but it replaces all
            raise Unclear("contradiction")
        if not is_closed(rules):
            raise Unclear("only some days")
    seasons = seasons_of(weeks)
    ret = "|".join(seasons) + "!" * bool(differs or unknown)
    if len(ret) > MAX_VALUE or len(seasons) > MAX_SEASONS:
        raise Unclear("too long")
    return ret


def is_closed(rules):
    """Whether a place is closed on all days"""
    return all(rule.state == "closed" for rule in rules) and all(
        Day(rules, date, weekday).is_closed for date in range(len(YEAR_DAYS)) for weekday in range(7)
    )


ZEROS = re.compile(r"(?<!\d)0?0:00 ?- ?0?0:00(?!\d)")


def evaluate_rules(text, normalized, today, until_late):
    """:param normalized: what KOpeningHours has made of the text. It writes 00:00-24:00 instead of 00:00-00:00."""
    return value_of(read_rules(normalized, today), until_late, bool(ZEROS.search(text)))


def make_evaluator(today):
    from PyKOpeningHours import PyKOpeningHours as library

    hours, error = library.OpeningHours(), library.Error
    # What it can't calculate itself is no problem here, because these rules are left out
    readable = (error.NoError, error.MissingRegion, error.MissingLocation, error.UnsupportedFeature)

    def value(text, until_late):
        if len(text) > MAX_TEXT or not text.isprintable():
            raise Unclear("too long" if len(text) > MAX_TEXT else "not understood")
        hours.setExpression(text)
        result = hours.error()
        if result == error.IncompatibleMode:
            raise Unclear("points in time")
        if result not in readable:
            raise Unclear("not understood")
        return evaluate_rules(text, hours.normalizedExpression(), today, until_late)

    return value


def main(date):
    value = make_evaluator(datetime.datetime.strptime(date, "%Y%m%d").date())
    value("24/7", False)  # so that everything is loaded
    # whoever needs too much memory gets an error, and whoever needs too long ends the program
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for line in sys.stdin:
        signal.setitimer(signal.ITIMER_PROF, SECONDS)
        try:
            result = value(*json.loads(line)), ""
        except Unclear as reason:
            result = None, str(reason)
        except (UnicodeError, MemoryError):
            result = None, "not understood"
        except Exception as error:  # noqa: BLE001
            # A fault in this file. One strange text of a stranger isn't worth stopping a build of hours for it.
            result = None, f"fault: {type(error).__name__}"
            print(f"{line.strip()}: {error!r}", file=sys.stderr)
        signal.setitimer(signal.ITIMER_PROF, 0)
        print(json.dumps(result), flush=True)


# ---------------------------------------------------------------------------------------------------------------------


def processor_time(process):
    """In seconds"""
    with open(f"/proc/{process.pid}/stat", encoding="ascii", errors="replace") as file:
        fields = file.read().rpartition(")")[2].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def run(texts, date):
    """Returns the results of the program until it ended, and why it ended if that was too early"""
    results, finished, reasons = [], threading.Event(), []

    def watch(process):
        """The program stops itself, but it can't if something is wrong with the timers of the system"""
        before, used, intervals = -1, 0, 0
        while not finished.wait(INTERVAL):
            if len(results) != before:
                before, used, intervals = len(results), processor_time(process), 0
                continue
            intervals += 1
            if processor_time(process) - used > SECONDS:
                reasons.append("too slow")
            elif intervals >= MAX_INTERVALS:
                reasons.append("standstill")
            else:
                continue  # the computer is busy with something else
            return process.kill()

    with tempfile.TemporaryFile("w+", encoding="ascii") as source:
        source.writelines(json.dumps(text) + "\n" for text in texts)
        source.seek(0)
        command = [sys.executable, *COMMAND, date]
        with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE, encoding="ascii") as process:
            watcher = threading.Thread(target=watch, args=(process,), daemon=True)
            watcher.start()
            try:
                results.extend(tuple(json.loads(line)) for line in process.stdout if line.endswith("\n"))
            finally:
                finished.set()
                watcher.join()
    if process.returncode > 0 or process.returncode == 0 and len(results) != len(texts):
        raise SystemExit("The opening hours can't be evaluated")
    if process.returncode == 0:
        return results, None
    if "standstill" in reasons:
        raise SystemExit("The evaluation of the opening hours doesn't get any time of the processor")
    if process.returncode == -signal.SIGPROF:
        reasons.append("too slow")
    return results, (reasons or ["killed" if process.returncode == -signal.SIGKILL else "crash"])[0]


def evaluate(texts, date):
    """
    Evaluates all texts in one process of this program. If it ends, a new process goes on. It tries the text again that
    the first one was busy with: a computer that stood still counts that as time of the processor as well. Only a text
    that ends the program twice is left out.

    :param texts: pairs of a text and whether it is a kind of place that is often open after midnight
    :param date: of the data, YYYYMMDD
    :return: {pair: (value or None, why there is none)}
    """
    ret, rest, suspect = {}, list(dict.fromkeys(texts)), None
    for _ in range(MAX_KILLED):
        results, why = run(rest, date)
        ret |= zip(rest, results)
        if not why:
            return ret
        rest = rest[len(results) :]
        if rest and rest[0] != suspect:
            suspect = rest[0]
        elif rest:
            if why == "killed":
                # that isn't about the text, the memory of the computer is full
                raise SystemExit("Something has killed the evaluation of the opening hours twice")
            ret[rest.pop(0)] = None, why
    raise SystemExit(f"The evaluation of the opening hours ended too early {MAX_KILLED} times")


if __name__ == "__main__":
    main(*sys.argv[1:])
