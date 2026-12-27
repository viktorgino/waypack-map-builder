"""Puts finished maps into a folder for a server, signs it and checks it. PUBLISHING.md says how to use it.

    publish key <file for the secret key>
    publish folder <new folder> (--first | --last <catalog.json>) [options] [<...-download> ...]
    publish sign <folder> <file with the secret key> [--last-key <64 digits>] [--not-uploaded]
    publish check <folder>

Only 'key' and 'sign' need the secret key, so they can run on another computer than the one that builds the maps.
"""

import argparse
import getpass
import json
import re
import shutil
import sys
from pathlib import Path

from waypack import catalog, check_package, signature, texts
from waypack.check_package import need
from waypack.check_server import LAST, SERVER, check, last_key
from waypack.manifest import ATTRIBUTION
from waypack.package import MANIFEST, hash_of

KEY_TEXT = """
The secret key is in {path}, encrypted with your password.
The public key is in {path}.pub. Everybody may know it:

    {public}

WHAT IT IS FOR. Apps only install an update without a question if it is signed with the same key as before. Whoever has
the file and the password can make maps that look like yours.

KEEP IT SAFE
 1. Copy the file to at least two places that aren't this computer, for example two USB sticks in different houses.
 2. Write the password on paper, or put it into a password manager. Don't keep it together with the file.
 3. Try each copy once you have a folder to sign: copy the file from the stick into a new folder in your home folder,
    say 'chmod 600 <that file>', sign with it, and delete it again. Directly from a stick it doesn't work, because most
    of them can't store that only you may read a file.
 4. Never put the file into a repository, a cloud folder that others can see, a message, or the folder for the server.

IF YOU LOSE the file or the password, nobody can bring them back. The installed maps go on working, but you can't sign
new ones. You need a new key then, and the apps have to learn it: see "Another key" in PUBLISHING.md.

IF SOMEBODY STEALS both, make a new key at once, and tell the people who use your maps. The thief can sign maps until
their apps don't know the old key any more. If only the file was stolen, the password protects you for some time: do the
same, but without a hurry.
"""


def ask_password(is_new=False):
    """From the keyboard, or the first line of the input if there is no keyboard"""
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("Password for the new key (at least 12 characters): " if is_new else "Password: ")
    if is_new:
        signature.check_password(password)
        need(getpass.getpass("The same again: ") == password, "these are two different passwords")
    return password


def make_key(path):
    path = path.absolute()
    public_path = path.with_name(path.name + ".pub")
    for file in (path, public_path):
        need(not file.exists(), f"{file} is there already, a key is never replaced")
    public = signature.make(path, ask_password(is_new=True))
    public_path.write_text(public.hex() + "\n", encoding="ascii")
    print(KEY_TEXT.format(path=path, public=public.hex()))


def show_news(folder, last, now):
    print()
    for line in texts.news(last, now):
        print(line)
    folders = sorted(path for path in (folder / SERVER).iterdir())
    files = [file for path in folders for file in path.iterdir()]
    print(f"\nTo upload: {len(folders)} folders with {len(files)} files, "
          f"{texts.size(sum(file.stat().st_size for file in files))}")  # fmt: skip


def make_folder(folder, builds, last_path, removed, maker, address):
    """
    :param builds: folders that end with -download, as build-region makes them
    :param last_path: the list that is on the server now, with its signature and key beside it, or None
    """
    need(folder.is_dir() and not any(folder.iterdir()), f"{folder} has to be a new or an empty folder")
    if address and address != "..":
        need(re.fullmatch("https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~-]+)*/?", address), "wrong address")
    last = None
    if last_path:
        files = [last_path.with_name(catalog.NAME + end) for end in ("", catalog.SIGNATURE, catalog.PUBLIC)]
        need(last_path.name == catalog.NAME, f"the last list has to have the name {catalog.NAME}")
        for file in files:
            need(file.is_file(), f"{file} is missing. Load the last list from your server, with .sig and .pub")
        (folder / LAST).mkdir()
        for file in files:
            shutil.copyfile(file, folder / LAST / file.name)
        data, signed, key = (file.read_bytes() for file in files)
        need(signature.fits(data, signed, key), "the last list was changed after it was signed")
        last = catalog.read(last_path)
    # It only gets its name when everything is right
    part = folder / f"{SERVER}.part"
    lists = part / catalog.FOLDER
    lists.mkdir(parents=True)
    manifests = []
    for build in builds:
        need(re.fullmatch("[0-9]{10}-download", build.name), f"{build} doesn't end with <build>-download")
        manifest = check_package.check_manifest(build)
        name = catalog.folder_name(manifest["region"], manifest["build"])
        need(not (part / name).exists(), f"{name} is there twice")
        need(not any(json.loads(data)["region"] == manifest["region"] for data in manifests),
             f"{manifest['region']} is there with two builds")  # fmt: skip
        print(f"Copying {name}", flush=True)
        # what else is in there stops the check
        shutil.copytree(build, part / name, symlinks=True, copy_function=shutil.copyfile)
        manifests.append((part / name / MANIFEST).read_bytes())
        (part / name / texts.PAGE).write_text(texts.package_page(manifests[-1]), encoding="utf-8", newline="\n")
    now = catalog.make(manifests, last, removed, maker, address and address.rstrip("/"))
    same = lambda value: {k: v for k, v in value.items() if k != "number"}  # noqa: E731
    need(manifests or same(now) != same(last), "nothing is different from the last list")
    catalog.write(lists / catalog.NAME, now)
    page = texts.catalog_page(now, [ATTRIBUTION])
    (lists / texts.PAGE).write_text(page, encoding="utf-8", newline="\n")
    part.rename(folder / SERVER)
    try:
        check(folder, is_signed=False)
    except BaseException:
        (folder / SERVER).rename(part)
        raise
    show_news(folder, last, now)
    print(f"\nFinished: {folder / SERVER}\nIt isn't signed yet: ./publish sign {folder} <file with the secret key>")


class Note:
    """
    Which list was the last one that was signed with a key, in the file <key>.last: its number and checksum.

    Two lists with the same number would both be right on their own, but the app takes the second one without a word,
    also if that goes back to older maps. It happens if somebody makes a folder with an old list by mistake.
    """

    def __init__(self, key_path):
        self._path = key_path.with_name(key_path.name + ".last")
        text = self._path.read_text(encoding="ascii") if self._path.exists() else ""
        found = re.fullmatch("([0-9]{1,16}) ([0-9a-f]{64})", text.strip())
        need(found or not text.strip(), f"{self._path} is damaged. Delete it, and compare the numbers yourself.")
        self.number, self._hash = (int(found[1]), found[2]) if found else (0, None)

    def is_followed_by(self, last_path, data):
        """
        :param last_path: the list that the new one was made from
        :param data: the new list
        """
        if hash_of(data) == self._hash:
            return True  # the same one again
        last = last_path.read_bytes() if last_path.exists() else b""
        number = json.loads(last)["number"] if last else 0
        # a higher number was signed with the same key on another computer
        return number > self.number or (number == self.number and (not number or hash_of(last) == self._hash))

    def write(self, data):
        self._path.write_text(f"{json.loads(data)['number']} {hash_of(data)}\n", encoding="ascii")


def sign(folder, key_path, last_key_text, is_not_uploaded=False):
    """Signs all of the folder. If it can't, the folder is as it was before."""
    server = folder / SERVER
    signature.check_file(key_path)
    lists = [path / catalog.NAME for path in server.glob(catalog.FOLDER)]
    signs = [path.with_name(path.name + end) for path in (*server.glob(f"*/{MANIFEST}"), *lists)
             for end in (catalog.SIGNATURE, catalog.PUBLIC)]  # fmt: skip
    before = {path: path.read_bytes() if path.exists() else None for path in (*lists, *signs)}
    try:
        # What was signed before, perhaps with another key, is signed again
        for path in signs:
            path.unlink(missing_ok=True)
        _sign(folder, key_path, last_key_text, is_not_uploaded)
    except BaseException:
        for path, data in before.items():
            if data is None:
                path.unlink(missing_ok=True)
            elif not path.exists() or path.read_bytes() != data:
                path.write_bytes(data)
        raise


def _sign(folder, key_path, last_key_text, is_not_uploaded):
    server, note = folder / SERVER, Note(key_path)
    trusted = signature.from_hex(last_key_text) if last_key_text else last_key(folder)
    last, now = check(folder, is_signed=False, trusted_last_key=trusted)
    show_news(folder, last, now)
    if not note.number:
        there = f"the list with the number {last['number']}" if last else "no list yet"
        print("\nThere is no note that this key has signed a list before. Look yourself: there has to be "
              f"{there} on your server.")  # fmt: skip
    print("\nAll of this gets your signature. Stop here if something is wrong.", flush=True)
    key = signature.Key(key_path, ask_password())
    # The one beside the last list could be from anybody who can write to the server
    need(not last or trusted == key.public or last_key_text,
         f"the last list was signed with the other key {trusted and trusted.hex()}. If that was yours, say so with "
         "--last-key <the 64 digits>. Otherwise somebody has changed your server.")  # fmt: skip
    for entry in catalog.maps(now).values():
        path = server / catalog.folder_name(entry["region"], entry["build"]) / MANIFEST
        if not path.exists():
            continue
        signed = key.sign(path.read_bytes())
        path.with_name(path.name + catalog.SIGNATURE).write_bytes(signed)
        path.with_name(path.name + catalog.PUBLIC).write_bytes(key.public)
        entry["manifest"] |= {"signature": signed.hex(), "key": key.public.hex()}
    path = server / catalog.FOLDER / catalog.NAME
    catalog.write(path, now)
    data = path.read_bytes()
    need(is_not_uploaded or note.is_followed_by(folder / LAST / catalog.NAME, data),
         f"your key has already signed another list with the number {note.number}, and this one with the number "
         f"{now['number']} doesn't follow it. Load the newest list from your server and make the folder again with "
         "that. Only if the other list never was on your server, say so with --not-uploaded.")  # fmt: skip
    path.with_name(path.name + catalog.PUBLIC).write_bytes(key.public)
    path.with_name(path.name + catalog.SIGNATURE).write_bytes(key.sign(data))
    print("\nSigned. Now everything is checked once more.", flush=True)
    check(folder, key=key.public, trusted_last_key=trusted)
    note.write(data)
    others = [region for region, entry in catalog.maps(now).items() if entry["manifest"]["key"] != key.public.hex()]
    if others:
        print(f"\nThese maps still have the signature of another key: {', '.join(others)}. PUBLISHING.md says when that "
              "is a problem.")  # fmt: skip
    print(f"\nSigned with the key {key.public.hex()}\nReady to be uploaded: {server}\n"
          f"First the packages, and the folder '{catalog.FOLDER}' at the end.")  # fmt: skip


def check_all(folder):
    last, now = check(folder)
    show_news(folder, last, now)
    key = (folder / SERVER / catalog.FOLDER / (catalog.NAME + catalog.PUBLIC)).read_bytes()
    print(f"\nEverything is right. It is signed with the key {key.hex()}")
    if last and last_key(folder) != key:
        print(f"The last list was signed with another one: {last_key(folder).hex()}")


def parse_arguments():
    parser = argparse.ArgumentParser(prog="publish", description="Puts finished maps into a folder for a server")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("key", help="make a new pair of keys")
    command.add_argument("file", type=Path, help="for the secret key, outside of any repository")
    command = commands.add_parser("folder", help="make a folder with new maps and the list of all maps")
    command.add_argument("folder", type=Path, help="a new one")
    command.add_argument("builds", type=Path, nargs="*", help="folders of finished builds that end with -download")
    begin = command.add_mutually_exclusive_group(required=True)
    begin.add_argument("--first", action="store_true", help="there is no list on the server yet")
    begin.add_argument("--last", type=Path, help="catalog.json from the server, with .sig and .pub beside it")
    command.add_argument(
        "--remove", action="append", default=[], metavar="REGION", help="take a region out of the list"
    )
    command.add_argument("--maker", help="who makes the maps, the app shows it. Otherwise as in the last list.")
    command.add_argument("--address", help="of the folder with all packages, if the list is somewhere else. '..' if it "
                         "is beside them again. Otherwise as in the last list.")  # fmt: skip
    command = commands.add_parser("sign", help="sign a folder and check it")
    command.add_argument("folder", type=Path)
    command.add_argument("key", type=Path, help="file with the secret key")
    command.add_argument("--last-key", help="the public key of the last list, if that was another one")
    command.add_argument("--not-uploaded", action="store_true", help="the last list that you have signed never was on "
                         "the server, this one is instead of it")  # fmt: skip
    command = commands.add_parser("check", help="check a signed folder")
    command.add_argument("folder", type=Path)
    return parser.parse_args()


def main():
    arguments = parse_arguments()
    try:
        if arguments.command == "key":
            make_key(arguments.file)
        elif arguments.command == "folder":
            make_folder(arguments.folder, arguments.builds, arguments.last, arguments.remove, arguments.maker,
                        arguments.address)  # fmt: skip
        elif arguments.command == "sign":
            sign(arguments.folder, arguments.key, arguments.last_key, arguments.not_uploaded)
        else:
            check_all(arguments.folder)
    except (check_package.Refused, signature.Wrong, KeyError, TypeError, ValueError, OSError) as error:
        kind = "" if isinstance(error, (check_package.Refused, signature.Wrong)) else f"{type(error).__name__}: "
        raise SystemExit(f"\nStopped: {kind}{error}")


if __name__ == "__main__":
    main()
