"""Checks a folder for a server before anything is published: ./publish check

    <folder>/server/catalog/               the list of all maps
    <folder>/server/<region>-<build>/      each new package
    <folder>/last/                         the list before, only to compare with it. Isn't for the server.

Each folder in server/ becomes a release on GitHub, or a folder on any other server. So there are no folders in them,
and no names that a server or Windows would change.
"""

import gzip
import json
import os
import re

from waypack import catalog, check_package, pmtiles, signature
from waypack.check_package import need
from waypack.package import DOWNLOADS, MANIFEST, PARTS, TOO_LARGE, check_download, hash_of
from waypack.texts import PAGE

SERVER, LAST = "server", "last"
MAX_FILES = 1000  # in a release on GitHub
# GitHub replaces other letters in the names of files, and Windows doesn't make a difference between a and A
FILE_NAME = "[A-Za-z0-9]([A-Za-z0-9._-]{0,98}[A-Za-z0-9])?"


class Privacy:
    """
    Looks for what the computer of the maker could have left in the files: his name, the name of the computer, paths and
    addresses. The script 'publish' says what they are.

    In the texts that this program writes the names must not be at all. The data of OpenStreetMap has all kinds of names
    and addresses, there it is only the folder of the user and "user@computer".
    """

    ADDRESS = re.compile(r"[\w.+-]+@[\w-]+\.\w+|(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
    PATH = re.compile(
        r"(?<![\w.])/(?:home|Users|root|tmp|mnt|media|opt|var|srv|github)/[\w./-]+|\b[A-Za-z]:\\+\w[\w\\.-]*"
    )

    def __init__(self, environment=os.environ):
        user, computer, home, *_ = environment.get("WAYPACK_COMPUTER", "").splitlines() + [""] * 3
        more = [line for line in environment.get("WAYPACK_PRIVATE", "").splitlines() if line.strip()]
        harmless = environment.get("WAYPACK_HARMLESS", "").split()
        everywhere = [f"{user}@{computer}"] if user and computer else []
        if len(home.strip("/")) > 1:
            everywhere.append(home.rstrip("/") + "/")
        self._words = [word for word in (user, computer) if word not in ("", "root", "localhost", *harmless)]
        self._everywhere = [text.encode() for text in (*everywhere, *more)]
        self._overlap = max(map(len, self._everywhere), default=1) - 1
        self._end = b""

    def check_text(self, name, text):
        self.check_data(name, text.encode())
        found = [word for word in self._words if re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text)]
        need(not found, f"{name} has '{found and found[0]}', which is the name of the user or of the computer. If it is "
             "only there by chance, say so with WAYPACK_HARMLESS=<the word> in front of the command.")  # fmt: skip
        # what is behind https:// is a path of a server
        for pattern, clean in ((self.ADDRESS, text), (self.PATH, re.sub(r"https?://[^\s\"<>)]+", "", text))):
            found = pattern.search(clean)
            need(not found, f"{name} has '{found and found[0]}', that looks like something private")

    def check_data(self, name, data):
        for text in self._everywhere:
            need(text not in data, f"{name} has '{text.decode()}', which is private")

    def start(self):
        self._end = b""

    def check_block(self, name, block):
        """Of a long file, one after the other. What is looked for can be on the border of two of them."""
        self.check_data(name, self._end + block)
        self._end = block[-self._overlap :] if self._overlap else b""


def _check_names(folder):
    """:return: the names of the files, sorted"""
    names = sorted(path.name for path in folder.iterdir())
    need(0 < len(names) <= MAX_FILES, f"{folder.name} has {len(names)} files, 1 to {MAX_FILES} are possible")
    need(
        len({name.lower() for name in names}) == len(names), f"two names in {folder.name} only differ in small letters"
    )
    for name in names:
        path = folder / name
        need(path.is_file() and not path.is_symlink(), f"{folder.name}/{name} isn't a file")
        is_right = re.fullmatch(FILE_NAME, name) and not re.fullmatch(catalog.DEVICE, name.split(".")[0].lower())
        need(is_right, f"a server or Windows would change the name {folder.name}/{name}")
        need(0 < path.stat().st_size < TOO_LARGE, f"{folder.name}/{name} is empty or too large")
    return names


def _check_signature(path, key, is_signed):
    """:return: the signature of a file, None if it isn't signed yet"""
    files = [path.with_name(path.name + end) for end in (catalog.SIGNATURE, catalog.PUBLIC)]
    if not is_signed:
        return None
    need(
        all(file.is_file() for file in files), f"{path.parent.name}/{path.name} isn't signed, './publish sign' does it"
    )
    signed, public = (file.read_bytes() for file in files)
    need(public == key, f"{path.parent.name}/{path.name} has another key")
    need(signature.fits(path.read_bytes(), signed, key), f"the signature of {path.parent.name}/{path.name} is wrong")
    return signed


def check_tiles(path, privacy):
    archive = pmtiles.Archive(path)
    need("openstreetmap.org/copyright" in archive.metadata["attribution"], "the tiles don't name OpenStreetMap")
    privacy.check_text(f"{path.name}, its description", json.dumps(archive.metadata, ensure_ascii=False))
    seen = set()
    for entry in archive.entries:
        if entry.offset not in seen:
            seen.add(entry.offset)
            privacy.check_data(path.name, gzip.decompress(archive.tile(entry)))


def check_package_folder(folder, entry, privacy, key, is_signed):
    """Everything in the folder of a package, with each byte of its files"""
    manifest = check_package.check_manifest(folder)
    data = (folder / MANIFEST).read_bytes()
    signs = {MANIFEST + catalog.SIGNATURE, MANIFEST + catalog.PUBLIC} if is_signed else set()
    names = _check_names(folder)
    expected = {MANIFEST, PAGE, *signs, *(DOWNLOADS[part["part"]][0] for part in manifest["parts"])}
    need(set(names) == expected, f"it has other files than it should: {', '.join(sorted(set(names) ^ expected))}")

    signed = _check_signature(folder / MANIFEST, key, is_signed)
    described = catalog.describe(data)
    for name in ("region", "build", "bounds", "min_navit", "kinds"):
        need(entry[name] == described[name], f"the list has another value for '{name}'")
    listed = entry["manifest"]
    need((listed["size"], listed["sha256"]) == (len(data), hash_of(data)), "the list has another manifest")
    if signed:
        need(
            (listed.get("signature"), listed.get("key")) == (signed.hex(), key.hex()), "the list has another signature"
        )

    page = (folder / PAGE).read_text(encoding="utf-8")
    texts = [value for source in manifest["attribution"] for value in map(source.get, ("text", "url", "licence_url"))]
    need(any("openstreetmap" in (value or "").lower() for value in texts), "the manifest doesn't name OpenStreetMap")
    need(all(value in page for value in texts if value), f"{PAGE} doesn't have the credit for the data")
    privacy.check_text(f"{folder.name}/{MANIFEST}", data.decode())
    privacy.check_text(f"{folder.name}/{PAGE}", page)
    for part in manifest["parts"]:
        name = part["installed"]["name"]
        privacy.start()
        check_package.check_download_file(part, folder, lambda block, name=name: privacy.check_block(name, block))
        if part["part"] == "tiles":
            check_tiles(folder / PARTS["tiles"], privacy)
    # the single file for copying (.waypack) has to be small enough as well, it has neither the page nor the key
    check_download(folder / name for name in expected - signs - {PAGE})


def read_last(folder, key):
    """
    The list before, None if this is the first one. Regions without a new build come from it, and it was on a server. So
    it is only used if its maker has signed it.

    :param key: the public key that it has to be signed with
    """
    folder = folder / LAST
    if not folder.exists():
        return None
    path = folder / catalog.NAME
    signed = path.with_name(path.name + catalog.SIGNATURE)
    need(key and path.is_file() and signed.is_file(), f"{folder} needs the list with its signature and key")
    need(signature.fits(path.read_bytes(), signed.read_bytes(), key), "the last list wasn't signed with this key")
    return catalog.read(path)


def last_key(folder):
    path = folder / LAST / (catalog.NAME + catalog.PUBLIC)
    return path.read_bytes() if path.is_file() else None


def check(folder, key=None, is_signed=True, trusted_last_key=None, privacy=None):
    """
    Stops at the first thing that isn't right

    :param folder: with server/ and last/
    :param key: the public one that everything has to be signed with. If it is None, it is the one in the folder.
    :param is_signed: False before the owner of the key has signed it
    :param trusted_last_key: the key of the last list. If it is None, it is the one beside that.
    :return: the last list, or None, and the new one
    """
    server, privacy = folder / SERVER, privacy or Privacy()
    need(server.is_dir(), f"there is no {server}")
    lists = server / catalog.FOLDER
    need(lists.is_dir(), f"there is no {lists}")
    path = lists / catalog.NAME
    signs = {catalog.NAME + catalog.SIGNATURE, catalog.NAME + catalog.PUBLIC} if is_signed else set()
    if is_signed:
        need(
            path.with_name(path.name + catalog.PUBLIC).is_file(), "the list isn't signed yet, './publish sign' does it"
        )
        key = key or path.with_name(path.name + catalog.PUBLIC).read_bytes()
    need(set(_check_names(lists)) == {catalog.NAME, PAGE, *signs}, f"{lists.name} has other files than it should")
    _check_signature(path, key, is_signed)
    now, last = catalog.read(path), read_last(folder, trusted_last_key or last_key(folder))
    # Not only a higher one: after the highest possible number there couldn't be another list
    number = last["number"] + 1 if last else 1
    need(now["number"] == number, f"the list has the number {now['number']} and not {number}")
    need(len(catalog.addresses(now)) == 1, f"the maps have several addresses: {', '.join(catalog.addresses(now))}")
    for name in (catalog.NAME, PAGE):
        privacy.check_text(f"{lists.name}/{name}", (lists / name).read_text(encoding="utf-8"))

    entries, before = catalog.maps(now), catalog.maps(last)
    folders = {catalog.folder_name(region, entry["build"]): entry for region, entry in entries.items()}
    there = {path.name for path in server.iterdir()} - {catalog.FOLDER}
    need(there <= set(folders), f"not in the list: {', '.join(sorted(there - set(folders)))}")
    for name, entry in folders.items():
        old = before.get(entry["region"])
        need(not old or entry["build"] >= old["build"], f"{name} is older than the one in the last list")
        need(not old or entry["build"] > old["build"] or entry["manifest"]["sha256"] == old["manifest"]["sha256"],
             f"{name} was published with another content")  # fmt: skip
        if name in there:
            print(f"Checking {name}", flush=True)
            try:
                check_package_folder(server / name, entry, privacy, key, is_signed)
            except (check_package.Refused, KeyError, TypeError, ValueError, OSError) as error:
                raise check_package.Refused(f"{name}: {error}")
            continue
        # It is on the server since an earlier time. Then it is as it was, only its name, group and address can be new,
        # and texts.news shows that.
        need(old, f"{name} is in the list, but its files aren't here")
        part = lambda value: {k: v for k, v in value.items() if k not in ("name", "parent", "manifest")}  # noqa: E731
        file = lambda value: {k: v for k, v in value["manifest"].items() if k != "url"}  # noqa: E731
        need((part(old), file(old)) == (part(entry), file(entry)), f"{name} isn't the one of the last list")
        need("signature" in entry["manifest"], f"{name} has no signature in the last list")
    times = [last["created"]] if last else []
    times += [json.loads((server / name / MANIFEST).read_bytes())["created"] for name in there]
    need(now["created"] == max(times), "the time of the list isn't the one of its newest map")
    return last, now
