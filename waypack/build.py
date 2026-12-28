"""Makes the Waypack of a region from an extract of OpenStreetMap: tiles, search index, routes and manifest.

    python3 -m waypack.build <region id> <extract.osm.pbf> <output folder> [--water <file>] [--number <1-99>]
                             [--replace] [--keep] [--only search|tiles|routing|finish]

    <output>/<region>/<build>-car/          the package as Navit opens it
    <output>/<region>/<build>-download/     the same for a server, compressed
    <output>/<region>/<build>-report.json   time, memory and disk space of each step
    <output>/<region>/<build>-counts.json   how much of everything is in it, for comparing the next build with it
    <output>/<region>/<build>-work/         only while it is running, and afterwards if something went wrong
    <output>/<region>/<build>-parts/        only with --only: the files that are finished, and what they were made from

The search index, the tiles and the routes don't need each other. With --only each of them can be made on another
computer, and "finish" makes the package of them when all are in the folder "-parts".

The first two only get their names after all checks. Each step is a program of its own, so its memory is free again
afterwards, and it can be tried alone. This file only knows their order.

Tilemaker and Valhalla only get one thread. With more of them two builds from the same data weren't the same.
"""

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from waypack import regions
from waypack.package import MANIFEST, PARTS, VARIANT, check_download, sha256

FINISH = "finish"
WATER = "https://osmdata.openstreetmap.de/download/water-polygons-split-4326.zip"


def size_of(folder):
    ret = 0
    for path, _, names in os.walk(folder):
        for name in names:
            try:
                # what it needs on the disk, some files have holes
                ret += os.stat(os.path.join(path, name)).st_blocks * 512
            except FileNotFoundError:
                pass  # deleted a moment ago
    return ret


class Steps:
    """Runs the programs one after the other and writes down what they need"""

    def __init__(self, work):
        self.report = {}
        self._work = work
        self._space = 0
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        while True:
            self._space = max(self._space, size_of(self._work))
            time.sleep(2)

    def run(self, name, *arguments):
        print(f"\n== {name}", flush=True)
        self._space, start = 0, time.monotonic()
        environment = os.environ | {"PYTHONHASHSEED": "0"}  # the same order of sets in each build
        command = [sys.executable, "-m", f"waypack.{name}", *map(str, arguments)]
        # with a group of its own, so that the programs that it starts can be stopped as well
        process = subprocess.Popen(command, env=environment, start_new_session=True)
        try:
            _, status, usage = os.wait4(process.pid, 0)
        except BaseException:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise
        process.returncode = os.waitstatus_to_exitcode(status)
        needed = {
            "seconds": round(time.monotonic() - start, 1),
            "cpu_seconds": round(usage.ru_utime + usage.ru_stime, 1),
            "largest_program_mb": round(usage.ru_maxrss * 1024 / 1e6),
            "work_folder_mb": round(max(self._space, size_of(self._work)) / 1e6),
        }
        self.report[name] = needed
        print(", ".join(f"{key} {value}" for key, value in needed.items()), flush=True)
        if process.returncode != 0:
            raise SystemExit(f"\n{name} failed. There is no package. What was made so far is in {self._work}")


def time_of(extract):
    """The time of the data. It names the build, so nobody has to think of a number."""
    command = ["osmium", "fileinfo", "-g", "header.option.osmosis_replication_timestamp", extract]
    ret = subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True).stdout.strip()
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", ret):
        raise SystemExit(f"{extract} doesn't say from which time its data is")
    return ret


def lock(path, wait=False):
    """Holds a file until this program ends, or stops with a message if another build has it"""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = open(path, "w")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        file.close()
        raise SystemExit(f"Another build of this region is running in {path.parent}")
    return file


def is_complete(archive):
    try:
        with zipfile.ZipFile(archive) as files:
            return files.testzip() is None
    except zipfile.BadZipFile:
        return False


def get_water(path):
    """The water polygons are the same for all regions, so they are only loaded once"""
    with lock(path.with_name(".lock"), wait=True):
        if path.is_file():
            return
        print(f"Loading {WATER}", flush=True)
        part = path.with_name(path.name + ".part")
        options = ["--fail", "--location", "--retry", "20", "--retry-all-errors", "--continue-at", "-", "--silent",
                   "--show-error"]  # fmt: skip
        # There is a new file each day. If an old download goes on with the new file, the result is damaged, and then
        # it is loaded from the start.
        for _ in range(2):
            subprocess.run(["curl", *options, "--output", part, WATER], check=True)
            if is_complete(part):
                part.rename(path)
                return
            print("The download is damaged", flush=True)
            part.unlink()
        raise SystemExit(f"{WATER} can't be loaded")


def parse_arguments():
    parser = argparse.ArgumentParser(prog="build-region", description="Makes the Waypack of a region")
    parser.add_argument("region", help="its id in regions/regions.json, for example gb-wls")
    parser.add_argument("extract", type=Path, help="data of OpenStreetMap, .osm.pbf")
    parser.add_argument("output", type=Path, help="folder for all packages")
    parser.add_argument("--water", type=Path, help="water-polygons-split-4326.zip, if it is there already")
    parser.add_argument("--number", type=int, default=1, help="for another build of the same data, from 1 on")
    parser.add_argument("--replace", action="store_true", help="delete a finished build with the same number first")
    parser.add_argument("--keep", action="store_true", help="don't delete the work folder")
    parser.add_argument("--only", choices=[*PARTS, FINISH], help="make one part, or the package of finished parts")
    return parser.parse_args()


def stop(number, _):
    raise SystemExit(f"Stopped by signal {number}")


def make_part(part, steps, region, build, osm_time, inputs, work, result):
    """
    :param inputs: the extract, and the water polygons for the tiles
    :param result: the file of the part
    """
    extract, *water = inputs
    if part == "search":
        steps.run("extract", extract, work / "objects.pickle")
        steps.run("index", region.id, build, work / "objects.pickle", result)
        (work / "objects.pickle").unlink()
    elif part == "tiles":
        seas, alerts = (work / "sea.geojson", work / "sea-pieces.geojson"), work / "alerts.txt"
        steps.run("sea", region.id, *water, *seas)
        steps.run("alerts", region.id, build, extract, alerts)
        steps.run("tiles", region.id, extract, *seas, alerts, work, result)
        # The tiles are most of the download and aren't compressed any more. The other steps of a large region take hours.
        check_download([result])
    else:
        steps.run("routing", region.id, build, osm_time[:10], extract, work, result)


def make_single_part(part, region, extract, osm_time, build, folder, arguments):
    """For --only: the file goes into the folder "-parts", with a note that says what it was made from"""
    work, parts = folder / f"{build}-work", folder / f"{build}-parts"
    inputs = [extract, find_water(arguments)] if part == "tiles" else [extract]
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    parts.mkdir(exist_ok=True)
    result, note = parts / PARTS[part], parts / f"{part}.json"
    # The note is the last one, because it says that the part is finished
    note.unlink(missing_ok=True)
    print(f"{region.name['en']}, build {build}, data of {osm_time}, only the part '{part}'", flush=True)
    sums = {path.name: sha256(path) for path in inputs}
    steps = Steps(work)
    make_part(part, steps, region, build, osm_time, inputs, work, work / result.name)
    (work / result.name).replace(result)
    content = {"extract": sums[extract.name], "sha256": sha256(result), "inputs": sums, "steps": steps.report}
    text = json.dumps(content, indent=2)
    (work / note.name).write_text(text + "\n", encoding="utf-8")
    (work / note.name).replace(note)
    if not arguments.keep:
        shutil.rmtree(work)
    print(f"\nFinished: {result}")


def take_parts(parts, extract, device):
    """
    Puts the finished parts into the package. All of them have to be from the same data, otherwise the search would
    find places that aren't on the map.

    :return: what they were made from, and what their steps needed
    """
    inputs, report = {extract.name: sha256(extract)}, {}
    for part, name in PARTS.items():
        if not (parts / f"{part}.json").is_file():
            raise SystemExit(f"{parts} doesn't have the finished part '{part}' yet, --only {part} makes it")
        note = json.loads((parts / f"{part}.json").read_bytes())
        if note["extract"] != inputs[extract.name]:
            raise SystemExit(f"{parts / name} was made from other data than {extract.name}")
        # not a copy, because the parts of a large region need gigabytes
        os.link(parts / name, device / name)
        if note["sha256"] != sha256(device / name):
            raise SystemExit(f"{parts / name} is damaged")
        inputs |= note["inputs"]
        report |= note["steps"]
    return inputs, report


def find_water(arguments):
    if arguments.water:
        return arguments.water
    water = arguments.output.resolve() / "cache" / "water-polygons-split-4326.zip"
    get_water(water)
    return water


def make(region, extract, osm_time, build, folder, arguments):
    """
    :param build: its number
    :param folder: of all builds of the region
    """
    package, downloads, work, report, counts = (
        folder / f"{build}-{name}" for name in (VARIANT, "download", "work", "report.json", "counts.json")
    )
    if package.exists() and not arguments.replace:
        raise SystemExit(f"{package} is there already. A finished build is never changed, --number makes another one.")
    water = None if arguments.only == FINISH else find_water(arguments)
    # from a build that has failed, or that was stopped before its package had its name
    for path in (work, downloads):
        shutil.rmtree(path, ignore_errors=True)
    device, load = work / "package", work / "download"
    for path in (device, load):
        path.mkdir(parents=True)
    if package.exists():
        # it loses its name at once, so that nobody finds a half of it if this is interrupted
        package.rename(work / "replaced")
        shutil.rmtree(work / "replaced")
    for path in (report, counts):
        path.unlink(missing_ok=True)
    print(f"{region.name['en']}, build {build}, data of {osm_time}", flush=True)

    steps = Steps(work)
    if arguments.only == FINISH:
        inputs, steps.report = take_parts(folder / f"{build}-parts", extract, device)
    else:
        inputs = {path.name: sha256(path) for path in (extract, water)}
        for part in ("search", "tiles", "routing"):
            needed = [extract, water] if part == "tiles" else [extract]
            make_part(part, steps, region, build, osm_time, needed, work, device / PARTS[part])
    steps.run("manifest", region.id, build, osm_time, device, load)
    steps.run("check_package", device, load)
    steps.run("check_content", region.id, extract, device, load, work / "counts.json")

    manifest = json.loads((device / MANIFEST).read_bytes())
    for part in manifest["parts"]:
        steps.report[part["part"] + "_bytes"] = {form: part[form]["size"] for form in ("installed", "download")}
    warning = check_download(load.iterdir())
    text = json.dumps({"build": build, "inputs": inputs, "steps": steps.report}, indent=2)
    report.write_text(text + "\n", encoding="utf-8")
    (work / "counts.json").rename(counts)
    # the package is the last one, because it says that everything is finished
    load.rename(downloads)
    device.rename(package)
    if not arguments.keep:
        shutil.rmtree(work)
        if arguments.only == FINISH:
            shutil.rmtree(folder / f"{build}-parts")
    if warning:
        print(f"\n{warning}")
    print(f"\nFinished: {package}")


def main():
    # the first program of a container only gets the signals that it asks for
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, stop)
    arguments = parse_arguments()
    region, extract = regions.find(arguments.region), arguments.extract.resolve()
    if arguments.water and not arguments.water.is_file():
        raise SystemExit(f"{arguments.water} doesn't exist")
    if not extract.is_file():
        raise SystemExit(f"{extract} doesn't exist")
    if not 1 <= arguments.number <= 99:
        raise SystemExit("The number of a build is between 1 and 99")
    # what the last step needs, so that nobody waits for hours to see that something is missing in it
    region.checks(), region.known(), region.outline()
    osm_time = time_of(extract)
    created = os.environ.get("SOURCE_DATE_EPOCH")  # for manifest.py
    if created and time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(created))) < osm_time:
        raise SystemExit(f"SOURCE_DATE_EPOCH={created} is before the time of the data, {osm_time}")
    build = f"{osm_time[:10].replace('-', '')}{arguments.number:02}"
    folder = arguments.output.resolve() / region.id
    # two builds at once would write into the same files
    with lock(folder / ".lock"):
        if arguments.only in PARTS:
            make_single_part(arguments.only, region, extract, osm_time, build, folder, arguments)
        else:
            make(region, extract, osm_time, build, folder, arguments)


if __name__ == "__main__":
    main()
