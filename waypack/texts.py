"""The texts for people: the pages of the packages and of the list, and what is new in a list"""

import json

from waypack import catalog
from waypack.package import MANIFEST

PAGE = "README.md"

# What each file is for. The other ones are described by their names.
FILES = {
    MANIFEST: "What the map is, and the checksums of its files",
    "tiles.pmtiles": "Drawing the map",
    "search.sqlite.zst": "Finding addresses and places",
    "routing-car.tar.zst": "Routes for cars, trucks and motorcycles",
    "routing-all.tar.zst": "Routes for all vehicles, bicycles and pedestrians",
}
MONTHS = "January February March April May June July August September October November December".split()


def day(build):
    text = str(build)
    return f"{int(text[6:8])} {MONTHS[int(text[4:6]) - 1]} {text[:4]}"


def size(count):
    if count >= 1e9:
        return f"{count / 1e9:.2f} GB"
    return f"{count / 1e6:.0f} MB" if count >= 1e8 else f"{count / 1e6:.1f} MB"


def _credit(attribution, what="this map is"):
    """What the licence of the data asks for"""
    ret = []
    for entry in attribution:
        source = f"[{entry['text']}]({entry['url']})" if entry.get("url") else entry["text"]
        licence = {"ODbL-1.0": "Open Database License (ODbL) 1.0"}.get(entry.get("licence"), entry.get("licence"))
        text = f"The data of {what} from: {source}."
        if licence:
            name = f"[{licence}]({entry['licence_url']})" if entry.get("licence_url") else licence
            text += f" It is available under the {name}."
        ret.append(text)
    ret.append(
        "A map is a database that was made from it, and is offered under the same licence. If you share a map, or "
        "something that you have made from it, keep this notice and use the same licence."
    )
    return "\n\n".join(ret)


def package_page(manifest_data):
    """For the page of a release, and for everybody who finds the folder"""
    manifest = json.loads(manifest_data)
    names = [manifest["name"]["en"]]
    names += sorted({name for name in manifest["name"].values()} - set(names))
    rows = [f"| `{MANIFEST}` | {FILES[MANIFEST]} | {len(manifest_data):,} |"]
    for part in manifest["parts"]:
        name = part["download"]["name"]
        rows.append(f"| `{name}` | {FILES.get(name, part['part'])} | {part['download']['size']:,} |")
    lines = [
        f"# {names[0]}, map of {day(manifest['build'])}",
        "",
        f"A map for navigation without the internet, in the format Waypack {manifest['version']}. "
        f"It has the data of OpenStreetMap from {manifest['osm_time'][:16].replace('T', ' ')} UTC. "
        f"The number of the build is {manifest['build']}.",
        "",
    ]
    if names[1:]:
        lines += [f"Other names of the region: {', '.join(names[1:])}.", ""]
    lines += [
        f"**You don't have to load these files yourself:** Navit from version {manifest['min_navit']} on does it, in "
        "its list of maps. It also checks the signature.",
        "",
        "| File | What it is for | Bytes |",
        "| --- | --- | --- |",
        *rows,
        "",
        "`manifest.json.sig` is the signature of the manifest, and `manifest.json.pub` the public key of the maker.",
        "",
        "Not everything in the map is right. Don't rely on it alone, the signs on the road count.",
        "",
        "## Licence",
        "",
        _credit(manifest["attribution"]),
    ]
    return "\n".join(lines) + "\n"


def catalog_page(entries, attribution):
    """For the folder of the list"""
    rows = []
    for entry in sorted(catalog.maps(entries).values(), key=lambda entry: entry["name"]["en"]):
        kind = entry["kinds"][0]
        rows.append(
            f"| {entry['name']['en']} | {day(entry['build'])} | {size(kind['download'])} | {size(kind['installed'])} |"
        )
    lines = [
        "# List of all maps",
        "",
        f"`{catalog.NAME}` is the list in which Navit finds the maps that it can install. This is number "
        f"{entries['number']}. Each new list replaces the files here, and has a higher number.",
        "",
        "| Region | Data from | Download | On the device |",
        "| --- | --- | --- | --- |",
        *rows,
        "",
        "## Licence",
        "",
        _credit(attribution, "these maps is"),
    ]
    return "\n".join(lines) + "\n"


def _place(entries):
    """Where the maps of a list are loaded from"""
    return " and ".join("beside the list" if place == ".." else place for place in catalog.addresses(entries))


def _other_news(last, now):
    """What isn't a new or a removed map. The checksums of the maps wouldn't show these changes."""
    ret = []
    old, new = (last or {}).get("maker"), now.get("maker")
    if old != new:
        ret.append(f"Maker:    {new or 'no name'}" + (f" instead of {old or 'no name'}" if last else ""))
    if last and _place(last) != _place(now):
        ret.append(f"Address:  The folders of all maps are now: {_place(now)}. Before: {_place(last)}")
    elif catalog.addresses(now) != [".."]:
        ret.append(f"Address:  The folders of all maps are: {_place(now)}")
    before = {entry["region"]: entry for entry in (last["regions"] if last else ())}
    for entry in now["regions"]:
        region, old, above = entry["region"], before.get(entry["region"]), entry.get("parent")
        if not old:
            if "build" not in entry:
                ret.append(f"Group:    {entry['name']['en']} ({region}) is new")
            continue
        for language in sorted(old["name"].keys() | entry["name"].keys()):
            names = [value["name"].get(language, "no name") for value in (entry, old)]
            if names[0] != names[1]:
                ret.append(f"Name:     {region} in the language '{language}': {names[0]} instead of {names[1]}")
        if above != old.get("parent"):
            ret.append(f"Group:    {entry['name']['en']} ({region}) is below {above or 'nothing'} now, and not below "
                       f"{old.get('parent') or 'nothing'}")  # fmt: skip
    return ret


def news(last, now):
    """What is different from the last list, in lines for the person who publishes it"""
    before, after = catalog.maps(last), catalog.maps(now)
    new, updated, same = [], [], []
    for region, entry in after.items():
        kind, old = entry["kinds"][0], before.get(region)
        name = f"{entry['name']['en']} ({region})"
        sizes = f"{size(kind['download'])} to load, {size(kind['installed'])} on the device"
        if not old:
            new.append(f"New:      {name}, data of {day(entry['build'])}, {sizes}")
        elif old["build"] != entry["build"]:
            change = kind["download"] - old["kinds"][0]["download"]
            more = f"{'+' if change > 0 else '-'}{size(abs(change))} to load" if abs(change) >= 1e5 else "about as large"
            dates = f"data of {day(entry['build'])} instead of {day(old['build'])}"
            if day(entry["build"]) == day(old["build"]):
                dates = f"another build of the data of {day(entry['build'])}"
            updated.append(f"Update:   {name}, {dates}, {sizes} ({more})")
        else:
            same.append(f"As before: {name}, data of {day(entry['build'])}")
    gone = [f"Gone:     {before[region]['name']['en']} ({region}). Who has it keeps it, but gets no more updates. "
            f"If it comes back, it needs a higher number than {before[region]['build']}."
            for region in before if region not in after]  # fmt: skip
    number = f"Number {now['number']}, " + (f"the last one was {last['number']}" if last else "the first list")
    return [number, *_other_news(last, now), *new, *updated, *gone, *same]
