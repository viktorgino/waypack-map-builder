"""The list of all maps that a server offers, with which the app finds them.

    {"format": "waypack-catalog", "version": "1.0", "number": 2, "created": "...", "maker": "...",
     "removed": {"<region>": {"build": 2026010101, "sha256": "..."}}, "regions": [...]}

A region is either a group with only an id, names and a parent, or a map that can be installed. The numbers always grow,
because the app refuses a list with a lower number than the last one.

"removed" has the last build of each region that was taken out of the list. The app doesn't read it. It is for the next
lists: a build that was published never gets another content, also if its region comes back.
"""

import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from waypack import regions
from waypack.check_package import Refused, depth, need
from waypack.package import MANIFEST, hash_of

NAME = "catalog.json"
FOLDER = "catalog"  # on the server, beside the ones of the packages
SIGNATURE, PUBLIC = ".sig", ".pub"  # at the end of the names of the list and of a manifest

# What the app accepts, see core/map_catalog.cpp in Navit
MAX_SIZE, MAX_DEPTH, MAX_REGIONS, MAX_KINDS, MAX_NAMES, MAX_LEVELS = 2_000_000, 8, 5000, 16, 200, 8
MAX_NUMBER = 1 << 52
BUILDS = 1_000_000_000, 9_999_999_999
REGION = "[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?"
DEVICE = "con|prn|aux|nul|(com|lpt)[0-9]"  # Windows can't have folders with these names
TIME = "20[0-9]{2}-[01][0-9]-[0-3][0-9]T[0-2][0-9]:[0-5][0-9]:[0-6][0-9]Z"


def folder_name(region, build):
    """Of a package on the server. A build never changes, so what is below this name doesn't either."""
    return f"{region}-{build}"


def write(path, catalog):
    part = path.with_name(path.name + ".part")  # if the disk is full, the old one is still there
    try:
        part.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def read(path):
    """A list that the app would accept"""
    data = Path(path).read_bytes()
    need(len(data) <= MAX_SIZE, "the list is too long")
    try:
        ret = json.loads(data)
    except ValueError:
        raise Refused("the list isn't JSON")
    check(ret)
    return ret


def maps(catalog):
    """The regions that can be installed, by their id"""
    return {entry["region"]: entry for entry in catalog["regions"] if "build" in entry} if catalog else {}


def published(catalog):
    """The last build of each region and the checksum of its manifest, also of the ones that were taken out"""
    ret = dict(catalog.get("removed", {})) if catalog else {}
    for region, entry in maps(catalog).items():
        ret[region] = {"build": entry["build"], "sha256": entry["manifest"]["sha256"]}
    return ret


def removed(last, entries):
    """What the next list has to say about regions that aren't in it any more"""
    return {region: build for region, build in sorted(published(last).items()) if region not in entries}


def addresses(catalog):
    """Of the folder with all packages, '..' if it is beside the list. All maps should have the same one."""
    ret = set()
    for entry in maps(catalog).values():
        url, end = entry["manifest"]["url"], f"/{folder_name(entry['region'], entry['build'])}/{MANIFEST}"
        need(url.endswith(end), f"{entry['region']} has the wrong address {url}")
        ret.add(url.removesuffix(end))
    return sorted(ret)


def check_follows(region, build, sha256, last):
    """Refuses a build that apps wouldn't load, or that would give a published one another content"""
    old = published(last).get(region)
    if not old:
        return
    need(build >= old["build"], f"{region}: the newer build {old['build']} was published, apps wouldn't load {build}")
    need(build > old["build"] or sha256 == old["sha256"],
         f"{region}: the build {build} was published with another content. A published build never changes, "
         "'./build-region ... --number 2' makes another one from the same data.")  # fmt: skip


def describe(data):
    """
    The entry of a package, still without the address, the name of its group and a signature

    :param data: the bytes of its manifest
    """
    manifest = json.loads(data)
    parts = manifest["parts"]
    kinds = []
    # the user can choose the vehicles that the routes are for, the other parts are always the same
    for routes in (part for part in parts if part["part"] == "routing"):
        chosen = [part for part in parts if part["part"] != "routing"] + [routes]
        sizes = {form: len(data) + sum(part[form]["size"] for part in chosen) for form in ("download", "installed")}
        kinds.append({"kind": routes["variant"] + ("-joined" if routes["joins"] else ""), **sizes})
    return {
        "region": manifest["region"],
        **({"parent": manifest["parent"]} if manifest.get("parent") else {}),
        "name": manifest["name"],
        "build": manifest["build"],
        "bounds": manifest["bounds"],
        "min_navit": manifest["min_navit"],
        "manifest": {"size": len(data), "sha256": hash_of(data)},
        "kinds": kinds,
    }


def make(manifests, last, without, maker, address):
    """
    The next list. Regions without a new build stay in it as they were.

    The same input gives the same list: the time in it is the one of the newest package.

    :param manifests: the bytes of the ones of the new packages
    :param last: the list before, or None
    :param without: ids of regions that shouldn't be in it any more
    :param maker: who makes the maps, None if it is the same as in the last list
    :param address: of the folder with all packages, '..' if it is beside the list, None if it is the same as in the
        last list
    """
    entries, times = maps(last), [last["created"]] if last else []
    for region in without:
        need(entries.pop(region, None), f"{region} isn't in the last list, so it can't be removed")
    for data in manifests:
        new = describe(data)
        check_follows(new["region"], new["build"], new["manifest"]["sha256"], last)
        entries[new["region"]] = new
        times.append(json.loads(data)["created"])
    need(entries, "there would be no map in the list")

    # Names and groups come from regions.json, so they can be corrected without a new map. What isn't in there stays as
    # it is.
    listed = regions.load()
    groups = {entry["region"]: entry for entry in (last["regions"] if last else ()) if "build" not in entry}
    known = groups | entries
    for entry in (*listed["groups"], *listed["regions"]):
        old = {key: value for key, value in known.get(entry["id"], {}).items() if key not in ("name", "parent")}
        parent = {"parent": entry["parent"]} if entry.get("parent") else {}
        known[entry["id"]] = {"region": entry["id"], **parent, "name": entry["name"], **old}
    used = set()
    for region in entries:
        while region and region not in used:
            need(region in known, f"the group {region} isn't in regions/regions.json")
            used.add(region)
            region = known[region].get("parent")
    result = [known[region] for region in sorted(used)]
    if not address and last:
        need(len(addresses(last)) == 1, "the last list has several addresses, say with --address which one is right")
        address = addresses(last)[0]
    for entry in result:
        if "build" in entry:
            url = f"{address or '..'}/{folder_name(entry['region'], entry['build'])}/{MANIFEST}"
            entry["manifest"] = {"url": url, **{k: v for k, v in entry["manifest"].items() if k != "url"}}
    maker = maker or (last or {}).get("maker")
    gone = removed(last, entries)
    ret = {
        "format": "waypack-catalog",
        "version": "1.0",
        "number": last["number"] + 1 if last else 1,
        "created": max(times),
        **({"maker": maker} if maker else {}),
        **({"removed": gone} if gone else {}),
        "regions": sorted(result, key=lambda entry: "build" in entry),
    }
    check(ret)
    return ret


def _is_text(value, longest):
    is_right = isinstance(value, str) and value.strip() and len(value) <= longest
    return is_right and not any(unicodedata.category(letter) == "Cc" for letter in value)


def _is_number(value, lowest, highest):
    return type(value) is int and lowest <= value <= highest


def _is_hex(value, size):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{2 * size}}}", value)


def _check_map(entry):
    need(_is_number(entry["build"], *BUILDS), "wrong number of the build")
    bounds = entry["bounds"]
    need(len(bounds) == 4 and all(type(v) in (int, float) and abs(v) <= m for v, m in zip(bounds, (180, 90) * 2)),
         "wrong bounds")  # fmt: skip
    need(bounds[1] <= bounds[3], "wrong bounds")
    need(re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){0,3}", entry["min_navit"]), "wrong version of Navit")
    kinds = entry["kinds"]
    need(0 < len(kinds) <= MAX_KINDS and len({kind["kind"] for kind in kinds}) == len(kinds), "wrong kinds of routes")
    for kind in kinds:
        need(kind["kind"] in ("car", "all", "car-joined", "all-joined"), "unknown kind of routes")
        need(all(_is_number(kind[form], 1, 10**12) for form in ("download", "installed")), "wrong sizes")
    manifest = entry["manifest"]
    need(_is_text(manifest["url"], 2000), "no address")
    url = urlsplit(urljoin("https://example.org/maps/catalog/catalog.json", manifest["url"]))
    need(url.scheme == "https" and url.hostname, "an address has to begin with https")
    need(not url.query and not url.fragment and not url.username, "an address with more than a path")
    path = f"/{folder_name(entry['region'], entry['build'])}/{MANIFEST}"
    need(url.path.endswith(path) and re.fullmatch("[A-Za-z0-9/._~-]+", url.path), "wrong address")
    need(_is_number(manifest["size"], 1, 1_000_000) and _is_hex(manifest["sha256"], 32), "wrong size or checksum")
    need("signature" not in manifest or _is_hex(manifest["signature"], 64), "wrong signature")
    need("key" not in manifest or _is_hex(manifest["key"], 32), "wrong key")


def check(catalog):
    """Refuses what the app would refuse, and also a region that the app would only leave out"""
    need(isinstance(catalog, dict) and depth(catalog) <= MAX_DEPTH, "the list has too many levels")
    need(catalog.get("format") == "waypack-catalog" and catalog.get("version") == "1.0", "the list has another format")
    try:
        need(_is_number(catalog["number"], 1, MAX_NUMBER), "the list has a wrong number")
        need(re.fullmatch(TIME, catalog["created"]), "the list has a wrong time")
        need("maker" not in catalog or _is_text(catalog["maker"], 100), "the name of the maker is too long")
        need(len(catalog["regions"]) <= MAX_REGIONS, "the list has too many regions")
        for region, build in catalog.get("removed", {}).items():
            need(re.fullmatch(REGION, region) and set(build) == {"build", "sha256"} and _is_hex(build["sha256"], 32)
                 and _is_number(build["build"], *BUILDS), "the list has a wrong region in 'removed'")  # fmt: skip
    except (AttributeError, KeyError, TypeError) as error:
        raise Refused(f"the list is damaged: {error}")
    known = {}
    for entry in catalog["regions"]:
        try:
            region = entry["region"]
            need(re.fullmatch(REGION, region) and not re.fullmatch(DEVICE, region), "wrong id")
            need(region not in known, "it is there twice")
            names = entry["name"]
            need("en" in names and len(names) <= MAX_NAMES, "no English name")
            need(
                all(re.fullmatch("[A-Za-z0-9-]{1,35}", key) and _is_text(names[key], 100) for key in names),
                "wrong name",
            )
            if "build" in entry:
                _check_map(entry)
        except (Refused, KeyError, TypeError, ValueError) as error:
            raise Refused(f"the list, {entry.get('region') if isinstance(entry, dict) else entry}: {error}")
        known[region] = entry
    for region in known:
        above, levels = known[region].get("parent"), 0
        while above:
            levels += 1
            need(above in known and "build" not in known[above], f"the list, {region}: the group {above} isn't there")
            need(levels <= MAX_LEVELS, f"the list, {region}: too many groups above it")
            above = known[above].get("parent")
