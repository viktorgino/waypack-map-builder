"""The order of a build and its folders, with steps that only write small files"""

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from waypack import build


def pretend(path, size):
    """A file that needs no space on the disk"""
    with open(path, "wb") as file:
        file.truncate(size)


class Steps:
    """Instead of the real ones"""

    fails = None
    tiles_size = 1000

    def __init__(self, work):
        self.report = {}

    def run(self, name, *arguments):
        self.report[name] = {}
        if name == self.fails:
            raise SystemExit(f"{name} failed")
        if name == "extract":
            arguments[1].write_text("objects")
        elif name in ("index", "routing"):
            arguments[-1].write_text(name)
        elif name == "tiles":
            pretend(arguments[-1], self.tiles_size)
        elif name == "manifest":
            (arguments[3] / "manifest.json").write_text('{"parts": []}')
            pretend(arguments[4] / "tiles.pmtiles", self.tiles_size)
        elif name == "check_content":
            arguments[4].write_text("{}")


class Folders(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.extract, self.water = self.folder / "data.osm.pbf", self.folder / "water.zip"
        self.extract.write_text("data")
        self.water.write_text("water")
        self.output = self.folder / "out" / "gb-wls"

    def build(self, steps=Steps, *options):
        command = ["build-region", "gb-wls", str(self.extract), str(self.folder / "out"), "--water", str(self.water),
                   *options]  # fmt: skip
        return self.run_with(steps, command)

    def run_with(self, steps, command):
        text = io.StringIO()
        with (mock.patch.object(build, "Steps", steps), mock.patch.object(sys, "argv", command),
              mock.patch.object(build, "time_of", lambda _: "2026-11-01T21:21:36Z"),
              contextlib.redirect_stdout(text)):  # fmt: skip
            build.main()
        return text.getvalue()

    def names(self):
        return sorted(path.name.removeprefix("2026110101-") for path in self.output.iterdir() if path.name != ".lock")

    def test_finished_build(self):
        self.assertIn(f"Finished: {self.output}", self.build())
        self.assertEqual(["car", "counts.json", "download", "report.json"], self.names())
        with self.assertRaisesRegex(SystemExit, "is there already"):
            self.build()

    def test_known_places(self):
        """Without them nothing is started, the last step would stop after hours"""
        with (mock.patch.object(build.regions.Region, "known", side_effect=SystemExit("known.json is missing")),
              self.assertRaisesRegex(SystemExit, "known.json is missing")):  # fmt: skip
            self.build()
        self.assertFalse(self.output.exists())

    def test_replace(self):
        self.build()
        old = self.output / "2026110101-car" / "old"
        old.touch()
        with build.lock(self.output / ".lock"):
            with self.assertRaisesRegex(SystemExit, "Another build"):
                self.build(Steps, "--replace")
        self.assertTrue(old.exists())  # the other build still needs its files
        self.build(Steps, "--replace")
        self.assertFalse(old.exists())
        self.assertEqual(["car", "counts.json", "download", "report.json"], self.names())
        # nothing of the old one is left if the new one is bad
        with self.assertRaisesRegex(SystemExit, "check_content failed"):
            self.build(type("Fails", (Steps,), {"fails": "check_content"}), "--replace")
        self.assertEqual(["work"], self.names())

    def test_failed_check(self):
        with self.assertRaisesRegex(SystemExit, "check_content failed"):
            self.build(type("Fails", (Steps,), {"fails": "check_content"}))
        self.assertEqual(["work"], self.names())
        self.build()
        self.assertEqual(["car", "counts.json", "download", "report.json"], self.names())

    def test_stopped_before_the_package_had_its_name(self):
        (self.output / "2026110101-download").mkdir(parents=True)
        (self.output / "2026110101-download" / "old").touch()
        self.build()
        self.assertIn("car", self.names())
        self.assertFalse((self.output / "2026110101-download" / "old").exists())

    def test_too_large(self):
        """It stops before the long steps for the routes"""
        steps = type("Large", (Steps,), {"tiles_size": 2_000_000_000})
        with mock.patch.object(steps, "run", autospec=True, side_effect=steps.run) as run:
            with self.assertRaisesRegex(SystemExit, "tiles.pmtiles has 2,000,000,000 bytes.*Split the region"):
                self.build(steps)
        self.assertEqual("tiles", run.call_args.args[1])
        self.assertEqual(["work"], self.names())

    def test_nearly_too_large(self):
        self.assertNotIn("Warning", self.build())
        shutil.rmtree(self.output)
        text = self.build(type("Large", (Steps,), {"tiles_size": 1_900_000_000}))
        self.assertRegex(text, r"Warning: the .waypack file with all parts has 1,900,\d+,\d+ bytes")
        self.assertIn("car", self.names())

    def test_parts_on_several_computers(self):
        for part in ("tiles", "routing"):
            self.build(Steps, "--only", part)
        self.assertEqual(["parts"], self.names())
        with self.assertRaisesRegex(SystemExit, "doesn't have the finished part 'search' yet"):
            self.build(Steps, "--only", "finish")
        self.build(Steps, "--only", "search")
        parts = self.output / "2026110101-parts"
        self.assertEqual(["routing.json", "routing.tar", "search.json", "search.sqlite", "tiles.json", "tiles.pmtiles"],
                         sorted(path.name for path in parts.iterdir()))  # fmt: skip
        self.water.unlink()  # only the tiles need it
        command = ["build-region", "gb-wls", str(self.extract), str(self.folder / "out"), "--only", "finish"]
        self.run_with(Steps, command)
        self.assertEqual(["car", "counts.json", "download", "report.json"], self.names())
        self.assertEqual("index", (self.output / "2026110101-car" / "search.sqlite").read_text())
        # the report is the same as of a build on one computer
        report = json.loads((self.output / "2026110101-report.json").read_text())
        self.assertEqual({"data.osm.pbf", "water.zip"}, set(report["inputs"]))
        self.assertEqual({"extract", "index", "sea", "alerts", "tiles", "routing", "manifest", "check_package",
                          "check_content"}, set(report["steps"]))  # fmt: skip

    def test_parts_that_do_not_fit(self):
        for part in ("search", "tiles", "routing"):
            self.build(Steps, "--only", part)
        parts = self.output / "2026110101-parts"
        content = (parts / "routing.tar").read_text()
        (parts / "routing.tar").write_text("damaged")
        with self.assertRaisesRegex(SystemExit, "routing.tar is damaged"):
            self.build(Steps, "--only", "finish")
        (parts / "routing.tar").write_text(content)
        self.extract.write_text("other data")
        with self.assertRaisesRegex(SystemExit, "was made from other data"):
            self.build(Steps, "--only", "finish")
        self.extract.write_text("data")
        # a failed check leaves the parts, so that not everything has to be made again
        with self.assertRaisesRegex(SystemExit, "check_content failed"):
            self.build(type("Fails", (Steps,), {"fails": "check_content"}), "--only", "finish")
        self.assertEqual(["parts", "work"], self.names())
        self.build(Steps, "--only", "finish")
        self.assertIn("car", self.names())

    def test_time_before_the_data(self):
        """A forgotten SOURCE_DATE_EPOCH of another build is noticed before the first step"""
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1762030896"}):
            with self.assertRaisesRegex(SystemExit, "1762030896 is before the time of the data, 2026-11-01"):
                self.build()
        self.assertFalse(self.output.exists())

    def test_part_that_fails(self):
        self.build(Steps, "--only", "tiles")
        with self.assertRaisesRegex(SystemExit, "tiles failed"):
            self.build(type("Fails", (Steps,), {"fails": "tiles"}), "--only", "tiles")
        with self.assertRaisesRegex(SystemExit, "doesn't have the finished part 'tiles' yet"):
            self.build(Steps, "--only", "finish")

    def test_part_that_is_too_large(self):
        steps = type("Large", (Steps,), {"tiles_size": 2_000_000_000})
        with self.assertRaisesRegex(SystemExit, "Split the region"):
            self.build(steps, "--only", "tiles")
        self.assertFalse((self.output / "2026110101-parts" / "tiles.json").exists())

    def test_two_at_once(self):
        with build.lock(self.output / ".lock"):
            with self.assertRaisesRegex(SystemExit, "Another build"):
                self.build()
        self.build()

    def test_missing_water(self):
        self.water.unlink()
        with self.assertRaisesRegex(SystemExit, "water.zip doesn't exist"):
            self.build()

    def test_signal(self):
        """The programs of a step are stopped as well"""
        program = """if True:
            import signal, sys, waypack.build as build
            from pathlib import Path
            signal.signal(signal.SIGTERM, build.stop)
            sys.executable = "sh"
            steps = build.Steps(Path(sys.argv[1]))
            real = build.subprocess.Popen
            build.subprocess.Popen = lambda command, **more: real(["sh", "-c", "sleep 61.5 & wait"], **more)
            print("ready", flush=True)
            steps.run("extract")
        """
        process = subprocess.Popen([sys.executable, "-c", program, self.folder], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)  # fmt: skip
        process.stdout.readline()
        time.sleep(1)
        process.send_signal(signal.SIGTERM)
        # without the group of the step this would wait for the end of "sleep", which has the same output
        _, errors = process.communicate(timeout=20)
        self.assertIn("Stopped by signal 15", errors)
        self.assertEqual(1, process.returncode)


class Water(unittest.TestCase):
    def test_old_part_of_another_file(self):
        with tempfile.TemporaryDirectory() as folder:
            source, path = Path(folder) / "server.zip", Path(folder) / "cache" / "water.zip"
            with zipfile.ZipFile(source, "w") as file:
                file.writestr("water", bytes(range(256)) * 100)
            path.parent.mkdir()
            Path(f"{path}.part").write_bytes(bytes(1000))
            with mock.patch.object(build, "WATER", source.as_uri()), contextlib.redirect_stdout(io.StringIO()):
                build.get_water(path)
            self.assertEqual(source.read_bytes(), path.read_bytes())


if __name__ == "__main__":
    unittest.main()
