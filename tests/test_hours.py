"""opening_hours of OpenStreetMap become the ranges of a week. Each kind of text that is left out has its reason."""

import datetime
import json
import tempfile
import unittest
from unittest import mock

from waypack import hours, plugs, week

# What a normal week from Monday to Friday, 9:00 to 17:00 is
WORK = "540-1020,1980-2460,3420-3900,4860-5340,6300-6780"

VALUES = {
    "Mo-Fr 09:00-17:00": WORK,
    "24/7": "0-10080",
    "Mo-Su 00:00-24:00": "0-10080",
    # in the way that people write
    "mon - fri 9am to 5pm": WORK,
    "Mo-Fr 09:00-17:00; Sa, Su off": WORK,
    "Mo-Fr 09:00-12:30; 13:30-17:00": "540-750,810-1020,1980-2190,2250-2460,3420-3630,3690-3900,4860-5070,5130-5340,"
    "6300-6510,6570-6780",
    # over midnight and over the end of the week
    "Fr 18:00-02:00": "6840-7320",
    "Mo 00:00-05:00": "0-300",
    "Su 20:00-03:00": "9840-10260",
    "Sa 20:00-26:00": "8400-8760",
    "Mo-Su 18:00-00:00": "1080-1440,2520-2880,3960-4320,5400-5760,6840-7200,8280-8640,9720-10080",
    "Mo 08:00-24:00; Tu 00:00-06:00": "480-1800",
    # Sunday is closed, but not for the ones who are still there since Saturday
    "Sa 18:00-01:00; Su off": "8280-8700",
    # only the last rule for a day counts, but a comma adds something to the ones before
    "Mo-Fr 09:00-17:00; We off": "540-1020,1980-2460,4860-5340,6300-6780",
    "Mo-Fr 09:00-17:00; We 10:00-12:00": "540-1020,1980-2460,3480-3600,4860-5340,6300-6780",
    "Mo-Fr 09:00-17:00, We 18:00-20:00": "540-1020,1980-2460,3420-3900,3960-4080,4860-5340,6300-6780",
    "Mo-Fr 09:00-17:00; Mo-Fr 12:00-13:00 off": "540-720,780-1020,1980-2160,2220-2460,3420-3600,3660-3900,4860-5040,"
    "5100-5340,6300-6480,6540-6780",
    # seasons
    "Mo-Fr 09:00-17:00; Dec 25-26 off": WORK + "|1225-1226:",
    "Apr-Sep Mo 10:00-16:00": "0401-0930:600-960",
    "Nov-Feb Mo 10:00-16:00": "1101-0229:600-960",
    # until the end of the winter, also in a leap year
    "Nov 01-Feb 28 Mo 10:00-16:00; Mar 01-Oct 31 Mo 09:00-17:00": "540-1020|1101-0229:600-960",
    # day and night, there is nothing else in the text
    "open": "0-10080",
    "open; Aug 12-Oct 20 off": "0-10080|0812-1020:",
    "Mo 10:00-16:00; Dec 24-Jan 02 off": "600-960|1224-0102:",
    "Oct-Mar Mo 10:00-16:00; Apr-Sep Mo 09:00-18:00": "600-960|0401-0930:540-1080",
    "off": "0101-1231:",
    # a rule that says the same as the others changes nothing
    "Mo-Fr 09:00-17:00 || off": WORK,
    "Mo-Fr 09:00-17:00, Fr 09:00-18:00": "540-1020,1980-2460,3420-3900,4860-5340,6300-6840",
    "Sa,Su 00:00-00:00; Fr 18:00-00:00": "6840-10080",
    "Mo-Su,PH 09:00-10:00": "540-600,1980-2040,3420-3480,4860-4920,6300-6360,7740-7800,9180-9240",
}
# A part is left out, and the "!" says so
DIFFERS = {
    "Mo-Fr 09:00-17:00; PH off": WORK,
    "PH,Mo-Fr 09:00-17:00": WORK,
    "Mo-Fr 09:00-17:00; SH off": WORK,
    # the later rule replaces the one for the holidays, but nobody means that
    "PH off; Mo-Fr 09:00-17:00": WORK,
    "Sa,PH off; Mo-Fr 09:00-17:00": WORK,
    "Mo-Fr 09:00-17:00, PH 10:00-12:00": WORK,
    "Mo-Fr 09:00-17:00; Sa off \"by appointment\"": WORK,
    "Mo-Fr 09:00-17:00; Sa[1] 10:00-12:00": WORK,
    "Mo-Fr 09:00-17:00; week 10 off": WORK,
    "Mo-Fr 09:00-17:00; easter -2 days off": WORK + "|0326-0326:",
    "Mo-Fr 09:00-17:00; 2028 May 01 off": WORK,
    # it is known when that is, like Easter
    "Mo-Fr 09:00-17:00; 2027 May 03 off": WORK + "|0503-0503:",
    "Mo-Fr 09:00-17:00; 2026 Dec 24-2027 Jan 04 off": WORK + "|1226-0104:",
    "Mo-Fr 09:00-17:00; 2026 Dec 01-2027 Jun 30 off": "0701-1225:" + WORK,
    "Mo 09:00-17:00; 2026 Dec 28 09:00-12:00": "540-1020|1228-1228:540-720,1980-2160,3420-3600,4860-5040,6300-6480,"
    "7740-7920,9180-9360",
    "closed \"for some weeks\"": "0101-1231:",
    "Mo-Fr 09:00-17:00; Sa 10:00-12:00 \"by appointment\"": WORK,
    "Mo-Fr 09:00-17:00 open \"ring the bell\"": WORK,
    "Mo-Fr 09:00-17:00 open, Mo-Fr 10:00-12:00 open \"kitchen\"": WORK,
    "Mo-Fr 09:00-17:00; Sa open \"by appointment\"": WORK,
    "Mo-Fr 09:00-17:00 || \"by appointment\"": WORK,
    "Mo-Fr 09:00-17:00+": WORK,
    # the comment is only about the first half hour
    "Mo 10:30-11:00 \"only for looking\", 11:00-17:00": "660-1020",
    # these are the days of the rule before, not all days
    "Mo-Fr 09:00-12:00, 14:00-16:00 open \"by appointment\"": "540-720,840-960,1980-2160,2280-2400,3420-3600,3720-3840,"
    "4860-5040,5160-5280,6300-6480,6600-6720",
}  # fmt: skip
NOTHING = {
    "\"by appointment\"": "comment",
    "Mo-Fr 09:00-17:00 \"by appointment\"": "comment",
    "unknown": "comment",
    "Mo-Su open \"by appointment\"": "comment",
    "Mo-Su 10:00-sunset": "sun",
    "sunrise-sunset": "sun",
    "Mo-Su 17:00+": "open end",
    "Mo-Sa 09:00-17:00; Su 10:00+": "open end",
    "Mo-Fr": "no times",
    "Mo-Sa 09:00-18:00, We open": "no times",
    "Mo-Fr open; Sa,Su off": "no times",
    "Apr-Sep Mo-Su 09:00-18:00; Oct-Mar open": "no times",
    "Mo 09:00": "points in time",
    "Mo-Sa 08:00-16:00/02:00": "points in time",
    "Mo-We 08:00-15:00; Th 08:00": "points in time",
    "Sa[1] 10:00-12:00": "only some days",
    "Mo-Su 10:00-17:00; week 44-12 off": "only some days",
    "2027 Apr 01-2027 Sep 30 Mo-Su 10:00-17:00": "only some days",
    # the first Saturday of each of these months, not each day until the first Saturday of December
    "Apr-Dec Sa[1] 12:00-17:30": "only some days",
    "PH off": "only some days",
    "Dec 24 09:00-12:00; week 1-30 Mo 09:00-17:00": "only some days",
    "2019 Mar 23-2021 Jul 19 off": "past years",
    # one of them is another day, or one is wrong
    "Mo-Fr 09:00-18:00,17:00-20:00": "contradiction",
    "Apr-Sep Mo-Fr 10:00-18:00; Sa 10:00-16:00": "contradiction",
    "Fr 18:00-02:00; Sa 00:00-02:00 off": "contradiction",
    "24/7; 20:00-06:00 off": "contradiction",
    # the comma adds something, but the time of Saturday is shorter
    "Mo-Sa 09:00-17:30, Sa 09:00-12:30": "contradiction",
    "Mo-Fr 09:00-12:00,14:00-17:00, We 09:00-12:00": "contradiction",
    # closed at all other times, or never open
    "Mo-Fr 08:30-17:30; Sa 09:00-12:00; closed": "contradiction",
    "Mo-Su 08:00-17:30; Mo-Su off \"winter\"": "contradiction",
    # it is closed on Sunday
    "Mo-Sa 09:00-17:00; Su 00:00-00:00": "contradiction",
    # the last rule would replace the one before, and Tuesday would be closed
    "Mo-We 10:00-24:00; Tu-Th 00:00-00:30": "contradiction",
    # 9 to 5 with the wrong clock
    "Mo-Fr 09:00-05:00": "12-hour clock",
    "Mo-Su 12:00-10:30": "12-hour clock",
    "Mo-Fr 09:00-13:00,14:00-05:00": "12-hour clock",
    "Mo-Sa 17:00-09:00; Su 11:00-15:00": "12-hour clock",
    "Feb 30 off": "no such day",
    "Mar Sa[48]-Nov Su[1] 10:00-24:00": "no such day",
    "Open Monday until late": "not understood",
    "Mo 48:00-46:00": "not understood",
    "": "not understood",
    "\0": "not understood",
    "Mo\n09:00-17:00": "not understood",
    "\ud800": "not understood",
    "Mo 09:00-17:00;" * 20: "too long",
}


class Hours(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # all in one go like in a build. The data is from the day after Christmas.
        cls.texts = [(text, False) for text in [*VALUES, *DIFFERS, *NOTHING]] + [("Mo-Su 17:00-03:00", True)]
        cls.results = hours.evaluate([*cls.texts, ("Mo-Fr 12:00-02:00", True), ("Mo-Fr 12:00-02:00", False)], "20261226")

    def value(self, text, until_late=False):
        return self.results[text, until_late]

    def test_values(self):
        for text, value in VALUES.items():
            with self.subTest(text):
                self.assertEqual((value, ""), self.value(text))

    def test_values_that_may_differ(self):
        for text, value in DIFFERS.items():
            with self.subTest(text):
                self.assertEqual((value + "!", ""), self.value(text))

    def test_nothing(self):
        for text, why in NOTHING.items():
            with self.subTest(text):
                self.assertEqual((None, why), self.value(text))

    def test_kind_of_place(self):
        """A bar can be open until 2:00, a shop that says so means 14:00 or something else"""
        self.assertIsNotNone(self.value("Mo-Fr 12:00-02:00", True)[0])
        self.assertEqual((None, "12-hour clock"), self.value("Mo-Fr 12:00-02:00"))

    def test_date_of_the_data(self):
        """Easter is the next one after it. The day of the build isn't asked for."""
        text = "Mo 09:00-17:00; easter off", False
        self.assertEqual("540-1020|0416-0416:!", hours.evaluate([text], "20280101")[text][0])
        self.assertEqual("540-1020|0328-0328:!", hours.evaluate([text], "20260601")[text][0])

    def test_date_within_a_range_that_moves(self):
        """Easter is on 28 March 2027 and on 16 April 2028. Both ends of the range are of the same year."""
        for text, results in (
            ("Mo 09:00-17:00; easter -2 days-easter +1 day off",
             {"20270325": "540-1020|0326-0329:!", "20270326": "540-1020|0326-0329:!",
              "20270327": "540-1020|0327-0329:!", "20270329": "540-1020|0329-0329:!",
              "20270330": "540-1020|0414-0417:!"}),
            # the rest of this summer, and the beginning of the next one
            ("easter-Oct 31 Mo 09:00-17:00", {"20270401": "540-1020|1101-0331:!", "20270601": "540-1020|1101-0415:!"}),
            ("Oct Su[-1]-easter Mo 09:00-17:00",
             {"20261224": "1031-0328:540-1020!", "20261027": "1027-0328:540-1020!"}),
        ):  # fmt: skip
            for date, value in results.items():
                with self.subTest(text, date=date):
                    self.assertEqual(value, hours.evaluate([(text, False)], date)[text, False][0])

    def test_all_can_be_read(self):
        for (text, _), (value, _) in self.results.items():
            if value:
                with self.subTest(text):
                    week.read(value)

    def test_strange_texts(self):
        """None of them stops the program, and none is a fault in it"""
        texts = ["Mo-" * 85, "(" * 255, "24/7;" * 51, "week 1-53/0 Mo 09:00-17:00", "Mo[99999999999] 09:00-17:00",
                 "9999 Jan 01-9999 Dec 31 off; Mo 09:00-10:00", "0001 Jan 01 off", "Mo 99999999999999:00-17:00",
                 "easter +9999999999 days off", "Jan 01 +999 days off", "PH +2147483648 days off", "Mo 00:00-48:00",
                 "2000-9999/1 Mo 09:00-10:00", "1000-1001 off; Feb 29", "Mo-Su 24:00-24:00", "Jan-", "||", "\x7f", "\u202e",
                 "٠٩:٠٠-١٧:٠٠", ",".join(["00:00-00:01"] * 21), "a" * 100_000]  # fmt: skip
        for (text, _), (value, why) in hours.evaluate([(text, True) for text in texts], "20261226").items():
            with self.subTest(text[:50]):
                self.assertFalse(why.startswith(("fault", "too slow")), why)
                if value:
                    week.read(value)


class ProgramThatEnds(unittest.TestCase):
    def evaluate(self, slow, seconds=1, **limits):
        """The one that evaluates is replaced by one that does something else for the text "slow" """
        program = f"""if 1:
            import os, signal, time
            from pathlib import Path
            from waypack import hours
            def value(text, late):
                if text == "slow":
                    {slow}
                return text
            hours.make_evaluator = lambda today: value
            hours.SECONDS = {seconds}
            hours.main("20260101")"""
        texts = [(text, False) for text in ("a", "slow", "b", "slow too", "c")]
        with mock.patch.multiple(hours, COMMAND=["-c", program], **limits):
            results = hours.evaluate(texts, "20260101")
        self.assertEqual([("a", ""), ("b", ""), ("slow too", ""), ("c", "")],
                         [results[text] for text in texts if text[0] != "slow"])  # fmt: skip
        return results["slow", False]

    def test_goes_on(self):
        """A text for which the program is stopped is left out, and the others still have their value"""
        self.assertEqual((None, "too slow"), self.evaluate("sum(iter(int, 1))", seconds=0.1))

    def test_without_the_timer_of_the_system(self):
        self.assertEqual((None, "too slow"), self.evaluate("sum(iter(int, 1))", seconds=0, INTERVAL=0.2, SECONDS=0.3))

    def test_crash(self):
        self.assertEqual((None, "crash"), self.evaluate("os.abort()"))

    def test_busy_computer(self):
        """If the program has to wait for a long time, each text still has its value"""
        self.assertEqual(("slow", ""), self.evaluate("time.sleep(1.5)", INTERVAL=0.1))

    def test_killed_once(self):
        """After a standstill of the computer, the time of the processor can be wrong. The text is tried again."""
        for name in ("SIGPROF", "SIGKILL"):
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                file = f"Path({folder!r}, 'x')"
                slow = f"{file}.exists() or ({file}.touch(), os.kill(os.getpid(), signal.{name}))"
                self.assertEqual(("slow", ""), self.evaluate(slow))

    def test_no_map_after_a_standstill(self):
        """A map in which something is missing by chance is worse than none"""
        for slow in ("time.sleep(100)", "os.kill(os.getpid(), signal.SIGKILL)"):
            with self.subTest(slow), self.assertRaises(SystemExit):
                self.evaluate(slow, INTERVAL=0.1, MAX_INTERVALS=5)


class Week(unittest.TestCase):
    def test_wrong_values(self):
        for value in ("", "!", "1-", "01-2", "5-5", "6-5", "10080-10081", "0-10081", "1-2,", "1-2;3-4", "1-2|3-4", "1-2|",
                      "0230-0301:", "1301-1302:", "101-102:", " 1-2", "1-2!!", "1-2|" * 51, "1" * 4001):  # fmt: skip
            with self.subTest(value[:20]), self.assertRaises(ValueError):
                week.read(value)

    def test_open(self):
        for value, moment, expected in (
            ("540-1020", "2026-12-28 09:00", True), ("540-1020", "2026-12-28 17:00", False),
            ("540-1020", "2026-12-29 09:00", False),
            # Sunday until Monday 3:00
            ("9960-10260", "2026-12-28 02:59", True), ("9960-10260", "2026-12-28 03:00", False),
            # the last one counts, and the night of the 24th goes on
            ("4800-5880|1225-1225:", "2026-12-25 01:00", True), ("4800-5880|1225-1225:", "2026-12-25 03:00", False),
            ("1101-0229:0-10080", "2027-01-05 12:00", True), ("1101-0229:0-10080", "2027-03-01 12:00", False),
            ("1101-0229:0-10080", "2028-02-29 23:59", True), ("0101-1231:", "2027-01-05 12:00", False),
        ):  # fmt: skip
            with self.subTest(f"{value} {moment}"):
                self.assertEqual(expected, week.is_open(value, datetime.datetime.fromisoformat(moment)))


class Plugs(unittest.TestCase):
    def test_values(self):
        for tags, value, unreadable in (
            ({"type2": "2", "type2:output": "22 kW", "chademo": "1", "type2_combo": "1", "type2_combo:output": "50kW"},
             "ccs:50,chademo,type2:22", 0),
            ({"type2_combo:output": "350 kW;40 kW", "type2": "no", "chademo": "0"}, "ccs:350", 0),
            ({"type2:output": "7000", "type2_cable:output": "22.08 KW"}, "type2:22.1", 0),
            ({"type2:output": "3.0"}, "type2:3", 0),
            # nobody knows what these mean
            ({"type2": "1", "type2:output": "32 A"}, "type2", 1), ({"type2:output": "150 kW"}, "type2", 1),
            ({"type2_combo:output": "2x70kW, 1x50kW"}, "ccs", 1), ({"type2_combo:output": "50 kW;?"}, "ccs", 1),
            # the number of plugs, and Type 2 under the wrong name
            ({"type2_combo:output": "2"}, "ccs", 1), ({"type2_combo:output": "7.4 kW"}, "ccs", 1),
            ({"chademo:output": "1", "type2:output": "1"}, "chademo,type2", 2),
            ({"type2_combo:output": "0"}, "ccs", 1), ({"type2_combo:output": "9" * 99}, "ccs", 1),
            ({"bs1363": "1"}, None, 0), ({}, None, 0),
        ):  # fmt: skip
            with self.subTest(json.dumps(tags)):
                found, wrong = plugs.plugs_of({f"socket:{key}": text for key, text in tags.items()})
                self.assertEqual((value, unreadable), (found, len(wrong)))
                if found:
                    plugs.read(found)

    def test_wrong_values(self):
        for value in ("", "ccs:", "ccs:0", "ccs:050", "ccs:5.0", "type2,ccs", "ccs,ccs", "ccs, type2", "other", "ccs:50 "):
            with self.subTest(value), self.assertRaises(ValueError):
                plugs.read(value)


if __name__ == "__main__":
    unittest.main()
