"""The folder for a server: small invented packages, and keys that only exist while this runs"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import shapely
import shapely.geometry

from waypack import catalog, check_server, manifest, pmtiles, publish, signature, texts, valhalla_tar
from waypack.check_package import Refused
from waypack.package import DOWNLOADS, MANIFEST, PARTS

PASSWORD = "four invented words here"
COMPUTER = "alice\nworkshop\n/home/alice"


def quiet(function, *arguments, **more):
    """:return: what it prints"""
    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        function(*arguments, **more)
    return text.getvalue()


def make_build(folder, region, build, name="One", search=b"words ", attribution="openstreetmap.org/copyright"):
    """:return: the folder for the download of a build, as build-region makes it"""
    package, downloads = folder / "package", folder / region / f"{build}-download"
    shutil.rmtree(package, ignore_errors=True)
    package.mkdir()
    downloads.mkdir(parents=True)
    metadata = {"attribution": attribution}
    content = pmtiles._compress(b"tile")
    pmtiles.write(package / PARTS["tiles"], [(0, content)], metadata, (-3.3, 51.4, -3.1, 51.6), (0, 0))
    (package / PARTS["search"]).write_bytes(search * 1000)
    (package / PARTS["routing"]).write_bytes(b"routes " * 1000)

    class Region:
        id, parent, languages, countries, timezones = region, None, ["en"], ["GB"], ["Europe/London"]
        routing_group = 9

        @staticmethod
        def outline():
            return shapely.geometry.MultiPolygon([shapely.box(-3.3, 51.4, -3.1, 51.6)])

    Region.name = {"en": name}
    tile = valhalla_tar.Tile(0, 0, 0, 0, "3.9.3", 1)
    text = str(build)
    with (mock.patch.object(manifest.regions, "find", lambda _: Region),
          mock.patch.object(manifest.valhalla_tar, "read", lambda _: [tile]),
          mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": str(1_800_000_000 + build % 1_000_000)})):  # fmt: skip
        quiet(manifest.main, region, text, f"{text[:4]}-{text[4:6]}-{text[6:8]}T20:00:00Z", package, downloads)
    return downloads


class Folder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.keys = Path(folder.name)
        cls.public = {name: signature.make(cls.keys / name, PASSWORD).hex() for name in ("first", "second")}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for note in self.keys.glob("*.last"):
            note.unlink()
        self.environment = {"WAYPACK_COMPUTER": COMPUTER}
        patch = mock.patch.dict(os.environ, self.environment)
        patch.start()
        self.addCleanup(patch.stop)

    def build(self, region="im", build=2026010101, **more):
        folder = self.root / f"build{len(list(self.root.iterdir()))}"
        folder.mkdir()
        return make_build(folder, region, build, **more)

    def folder(self, name, builds, last=None, removed=(), maker=None, address=None):
        folder = self.root / name
        folder.mkdir()
        last = last and last / "server" / "catalog" / "catalog.json"
        self.text = quiet(publish.make_folder, folder, builds, last, removed, maker, address)
        return folder

    def sign(self, folder, key="first", last_key=None, password=PASSWORD, is_not_uploaded=False):
        with mock.patch.object(publish, "ask_password", lambda: password):
            self.text = quiet(publish.sign, folder, self.keys / key, last_key, is_not_uploaded)
        return folder

    def change(self, folder, make):
        """What somebody on the computer that builds could do before the list is signed"""
        now = self.read(folder)
        make(now)
        catalog.write(folder / "server" / "catalog" / "catalog.json", now)

    def signed(self, name, builds, last=None, **more):
        return self.sign(self.folder(name, builds, last, **more))

    def read(self, folder):
        return json.loads((folder / "server" / "catalog" / "catalog.json").read_bytes())

    def files(self, folder):
        root = folder / "server"
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def refused(self, message, function, *arguments, **more):
        with self.assertRaisesRegex((Refused, signature.Wrong, ValueError), message):
            quiet(function, *arguments, **more)


class Publishing(Folder):
    def test_first_list(self):
        builds = [self.build(), self.build("gb-wls", 2026110101)]
        folder = self.folder("a", builds, maker="Example Maps")
        self.assertIn("New:      Isle of Man (im), data of 1 January 2026", self.text)
        self.refused("isn't signed", publish.check_all, folder)
        self.sign(folder)
        self.assertIn(self.public["first"], self.text)
        self.assertIn("Everything is right", quiet(publish.check_all, folder))
        self.assertEqual({
            "catalog/catalog.json", "catalog/catalog.json.sig", "catalog/catalog.json.pub", "catalog/README.md",
            *(f"{name}/{file}" for name in ("im-2026010101", "gb-wls-2026110101")
              for file in ("manifest.json", "manifest.json.sig", "manifest.json.pub", "README.md", "tiles.pmtiles",
                           "search.sqlite.zst", "routing-car.tar.zst"))}, set(self.files(folder)))  # fmt: skip
        now = self.read(folder)
        self.assertEqual((1, "Example Maps"), (now["number"], now["maker"]))
        # the groups are first, and only the ones that are needed
        self.assertEqual(["europe", "gb", "gb-wls", "im"], [entry["region"] for entry in now["regions"]])
        wales = now["regions"][2]
        self.assertEqual(("gb", "Cymru"), (wales["parent"], wales["name"]["cy"]))
        self.assertEqual("../gb-wls-2026110101/manifest.json", wales["manifest"]["url"])
        data = [file.stat().st_size for file in builds[1].iterdir()]
        self.assertEqual([("car", sum(data))], [(kind["kind"], kind["download"]) for kind in wales["kinds"]])

    def test_the_same_again(self):
        builds = [self.build(), self.build("gb-wls", 2026110101)]
        self.assertEqual(self.files(self.signed("a", builds)), self.files(self.signed("b", builds[::-1])))

    def test_update(self):
        first = self.signed("a", [self.build(), self.build("gb-wls", 2026110101)], maker="Example Maps")
        second = self.signed("b", [self.build("gb-wls", 2026120101)], first)
        self.assertRegex(self.text, r"Update:   Wales \(gb-wls\), data of 1 December 2026 instead of 1 November 2026")
        self.assertIn("(about as large)", self.text)
        self.assertIn("As before: Isle of Man (im)", self.text)
        # only what is new has to be uploaded
        self.assertEqual({"gb-wls-2026120101", "catalog"}, {path.name for path in (second / "server").iterdir()})
        before, now = self.read(first), self.read(second)
        self.assertEqual((2, "Example Maps"), (now["number"], now["maker"]))
        self.assertEqual(before["regions"][3], now["regions"][3])
        self.assertIn("signature", now["regions"][3]["manifest"])
        self.folder("again", [self.build("gb-wls", 2026120102)], second)
        self.assertIn("another build of the data of 1 December 2026", self.text)
        third = self.signed("c", [], second, removed=["im"])
        self.assertIn("Gone:     Isle of Man", self.text)
        self.assertEqual(["europe", "gb", "gb-wls"], [entry["region"] for entry in self.read(third)["regions"]])

    def test_builds_that_cant_follow(self):
        first = self.signed("a", [self.build(build=2026110101)])
        self.refused("newer build", self.folder, "older", [self.build(build=2026100101)], first)
        other = self.build(build=2026110101, search=b"other ")
        self.refused("never changes", self.folder, "other", [other], first)
        self.refused("nothing is different", self.folder, "nothing", [], first)
        self.refused("isn't in the last list", self.folder, "removed", [other], first, removed=["gb-sct"])
        self.refused("two builds", self.folder, "two", [self.build(), self.build(build=2026010102)])

    def test_address(self):
        folder = self.signed("a", [self.build()], address="https://example.org/maps/")
        url = self.read(folder)["regions"][1]["manifest"]["url"]
        self.assertEqual("https://example.org/maps/im-2026010101/manifest.json", url)
        self.refused("wrong address", self.folder, "b", [self.build()], address="http://example.org")

    def test_address_stays(self):
        """Otherwise all maps of a list on another server would be gone with its first update"""
        urls = lambda folder: [e["manifest"]["url"] for e in self.read(folder)["regions"] if "build" in e]  # noqa: E731
        builds = [self.build(), self.build("gb-wls", 2026110101)]
        first = self.signed("a", builds, address="https://example.org/maps")
        self.assertIn("The folders of all maps are: https://example.org/maps\n", self.text)
        second = self.signed("b", [self.build(build=2026010102)], first)
        self.assertEqual(["https://example.org/maps/gb-wls-2026110101/manifest.json",
                          "https://example.org/maps/im-2026010102/manifest.json"], urls(second))  # fmt: skip
        # another one is for all of them, and the owner sees it
        third = self.signed("c", [], second, address="..")
        self.assertIn("are now: beside the list. Before: https://example.org/maps\n", self.text)
        self.assertEqual(["../gb-wls-2026110101/manifest.json", "../im-2026010102/manifest.json"], urls(third))

    def test_a_removed_region_comes_back(self):
        first = self.signed("a", [self.build(), self.build("gb-wls", 2026110101)])
        second = self.signed("b", [], first, removed=["im"])
        self.assertIn("If it comes back, it needs a higher number than 2026010101.", self.text)
        self.assertEqual({"im"}, set(self.read(second)["removed"]))
        third = self.signed("c", [self.build("gb-wls", 2026120101)], second)
        self.assertEqual(2026010101, self.read(third)["removed"]["im"]["build"])
        self.refused("another content", self.folder, "d", [self.build(search=b"other ")], third)
        self.refused("newer build 2026010101", self.folder, "e", [self.build(build=2025120101)], third)
        self.assertNotIn("removed", self.read(self.folder("f", [self.build(build=2026010102)], third)))
        self.folder("g", [self.build()], third)  # the same one
        # the computer that builds can't make the list forget it
        folder = self.folder("h", [self.build("gb-wls", 2026120102)], third)
        self.change(folder, lambda now: now.pop("removed"))
        self.refused("in 'removed'", self.sign, folder)

    def test_what_the_owner_reads_before_signing(self):
        first = self.signed("a", [self.build(), self.build("gb-wls", 2026110101)], maker="Example Maps")
        self.assertIn("Maker:    Example Maps\n", self.text)
        self.assertIn("Group:    United Kingdom (gb) is new\n", self.text)
        self.assertNotIn("Address:", self.text)
        folder = self.folder("b", [self.build(build=2026010102)], first)
        for word in ("Maker:", "Group:", "Address:", "Name:"):
            self.assertNotIn(word, self.text)

        def change(now):
            now["maker"] = "Other Maps"
            now["regions"][1]["name"]["en"] = "Britain"
            now["regions"][2]["name"]["en"] = "Lincoln"
            now["regions"][2]["parent"] = "europe"
            for entry in now["regions"][2:]:
                entry["manifest"]["url"] = entry["manifest"]["url"].replace("..", "https://example.org/x")

        self.change(folder, change)
        self.sign(folder)
        for line in ("Maker:    Other Maps instead of Example Maps",
                     "Name:     gb in the language 'en': Britain instead of",
                     "Name:     gb-wls in the language 'en': Lincoln instead of Wales",
                     "Group:    Lincoln (gb-wls) is below europe now, and not below gb",
                     "are now: https://example.org/x. Before: beside the list"):  # fmt: skip
            self.assertIn(line, self.text.split("All of this gets your signature")[0])

    def test_changes_that_get_no_signature(self):
        first = self.signed("a", [self.build(), self.build("gb-wls", 2026110101)])
        wales = lambda now: now["regions"][2]["manifest"]  # noqa: E731
        cases = {
            "number 4503599627370496 and not 2": lambda now: now.update(number=1 << 52),
            "several addresses": lambda now: wales(now).update(
                url="https://example.org/gb-wls-2026110101/manifest.json"
            ),
            "the time of the list": lambda now: now.update(created="2099-01-01T00:00:00Z"),
        }
        for i, (message, make) in enumerate(cases.items()):
            with self.subTest(message):
                folder = self.folder(f"b{i}", [self.build(build=2026010102)], first)
                self.change(folder, make)
                self.refused(message, self.sign, folder)
        folder = self.folder("c", [self.build()])
        self.change(folder, lambda now: now.update(number=2))
        self.refused("number 2 and not 1", self.sign, folder)

    def test_a_region_of_somebody_else(self):
        """It isn't in regions.json"""
        folder = self.signed("a", [self.build("xx-one", name="One")])
        self.assertEqual([("xx-one", {"en": "One"})], [(e["region"], e["name"]) for e in self.read(folder)["regions"]])
        self.signed("b", [self.build()], folder)

    def test_changed_after_signing(self):
        folder = self.signed("a", [self.build()])
        server = folder / "server"
        for name in ("im-2026010101/manifest.json", "im-2026010101/tiles.pmtiles", "im-2026010101/search.sqlite.zst",
                     "catalog/catalog.json", "catalog/catalog.json.sig", "catalog/catalog.json.pub",
                     "im-2026010101/manifest.json.sig", "im-2026010101/manifest.json.pub"):  # fmt: skip
            with self.subTest(name):
                path = server / name
                data = path.read_bytes()
                path.write_bytes(data[:40] + bytes([data[40 % len(data)] ^ 1]) + data[41:] if len(data) > 40
                                 else data[:-1] + bytes([data[-1] ^ 1]))  # fmt: skip
                with self.assertRaises((Refused, ValueError, OSError)):
                    quiet(publish.check_all, folder)
                path.write_bytes(data)
        quiet(publish.check_all, folder)

    def test_other_files(self):
        folder = self.signed("a", [self.build()])
        for name in ("im-2026010101/notes.txt", "im-2026010101/con.txt", "im-2026010101/Karte für alle",
                     "im-2026010101/TILES.pmtiles", "catalog/my.key", "gb-wls-2026110101/manifest.json"):  # fmt: skip
            with self.subTest(name):
                path = folder / "server" / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("x")
                self.refused("", publish.check_all, folder)
                path.unlink()
        (folder / "server" / "gb-wls-2026110101").rmdir()
        path = folder / "server" / "im-2026010101" / texts.PAGE
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("opendatacommons.org", "example.org"), encoding="utf-8")
        self.refused("credit", publish.check_all, folder)
        path.unlink()
        path.symlink_to("/etc/passwd")
        self.refused("isn't a file", publish.check_all, folder)

    def test_packed_files(self):
        """The manifest is right about the packed file, but the device would refuse what is in it"""

        def change(build, make):
            path = build / DOWNLOADS["search"][0]
            make(path)
            data = json.loads((build / MANIFEST).read_bytes())
            data["parts"][1]["download"] |= {
                "size": path.stat().st_size,
                "sha256": publish.catalog.hash_of(path.read_bytes()),
            }
            manifest.write(build / MANIFEST, data)
            return build

        zstd = lambda *options, data: subprocess.run(  # noqa: E731
            ["zstd", "-q", "-c", *options], input=data, stdout=subprocess.PIPE, check=True).stdout  # fmt: skip
        right = b"words " * 1000
        cases = {
            "more than": lambda path: path.write_bytes(zstd(data=right + b"x")),
            "another size": lambda path: path.write_bytes(zstd(data=right[:-1])),
            "doesn't unpack to": lambda path: path.write_bytes(zstd(data=right[:-1] + b"x")),
            "single frame": lambda path: path.write_bytes(zstd(data=right[:100]) + zstd(data=right[100:])),
        }
        for i, (message, make) in enumerate(cases.items()):
            with self.subTest(message):
                self.refused(message, self.folder, f"a{i}", [change(self.build(), make)])

    def test_nothing_private(self):
        self.refused("private", self.folder, "a", [self.build(search=b"/home/alice/maps/")])
        self.refused("private", self.folder, "b", [self.build(search=b"alice@workshop")])
        # her name can be the one of a place, but not of a maker
        self.folder("c", [self.build(search=b"Alice Street, alice")])
        self.refused("name of the user", self.folder, "d", [self.build()], maker="alice")
        with mock.patch.dict(os.environ, {"WAYPACK_HARMLESS": "alice"}):
            self.folder("e", [self.build()], maker="alice")
        for i, maker in enumerate(("me@example.org", "192.168.1.20", "/home/bob/maps", "C:\\Users\\bob")):
            self.refused("something private", self.folder, f"f{i}", [self.build()], maker=maker)
        self.refused("private", self.folder, "g", [self.build(attribution="openstreetmap.org/copyright /home/alice/x")])
        with mock.patch.dict(os.environ, {"WAYPACK_PRIVATE": "Lincoln Road 7\n"}):
            self.refused("Lincoln Road 7", self.folder, "h", [self.build(search=b"Lincoln Road 7")])

    def test_private_text_between_two_blocks(self):
        privacy = check_server.Privacy({"WAYPACK_COMPUTER": COMPUTER})
        privacy.check_block("x", b"abc /home/al")
        self.refused("private", privacy.check_block, "x", b"ice/x")
        privacy.start()
        privacy.check_block("x", b"ice/x")

    def test_credit(self):
        self.refused("name OpenStreetMap", self.folder, "a", [self.build(attribution="nobody")])
        folder = self.folder("b", [self.build()])
        for name in ("im-2026010101", "catalog"):
            text = (folder / "server" / name / texts.PAGE).read_text(encoding="utf-8")
            self.assertIn("[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright)", text)
            self.assertIn("[Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/)", text)


class Keys(Folder):
    def test_two_lists_with_the_same_number(self):
        first = self.signed("a", [self.build(), self.build("gb-wls", 2026110101)])
        self.assertIn("there has to be no list yet on your server", self.text)
        second = self.signed("b", [self.build("gb-wls", 2026120101)], first)
        self.assertNotIn("There is no note", self.text)
        self.sign(second)  # the same one again
        # an old list by mistake: it would offer the old map of Wales again
        other = self.folder("c", [self.build(build=2026010102)], first)
        before = self.files(other)
        self.refused("another list with the number 2", self.sign, other)
        self.assertEqual(before, self.files(other))
        self.refused("another list with the number 2", self.sign, self.folder("d", [self.build(search=b"other ")]))
        self.sign(other, is_not_uploaded=True)
        self.signed("e", [], other, removed=["im"])
        # signed on another computer, or the note is lost
        (self.keys / "first.last").unlink()
        self.sign(second)
        self.assertIn("there has to be the list with the number 1 on your server", self.text)
        (self.keys / "first.last").write_text("1 " + "0" * 64)
        self.signed("f", [], second, removed=["im"])
        (self.keys / "first.last").write_text("one")
        self.refused("is damaged", self.sign, second)

    def test_the_folder_stays_if_it_cant_be_signed(self):
        folder = self.folder("a", [self.build()])
        unsigned = self.files(folder)
        self.refused("password is wrong", self.sign, folder, password="another password")
        self.assertEqual(unsigned, self.files(folder))
        self.sign(folder)
        signed = self.files(folder)
        self.refused("password is wrong", self.sign, folder, password="another password")
        self.assertEqual(signed, self.files(folder))
        # something goes wrong in the middle
        with mock.patch.object(catalog.Path, "replace", side_effect=OSError("the disk is full")):
            with self.assertRaisesRegex(OSError, "full"):
                self.sign(folder, "second")
        self.assertEqual(signed, self.files(folder))

    def test_another_key(self):
        first = self.signed("a", [self.build(), self.build("gb-wls", 2026110101)])
        second = self.folder("b", [self.build("gb-wls", 2026120101)], first)
        self.refused("other key", self.sign, second, "second")
        self.sign(second, "second", self.public["first"])
        self.assertIn("still have the signature of another key: im.", self.text)
        self.assertIn("another one", quiet(publish.check_all, second))
        # the packages that are in the folder all get the new key, also without a new build
        builds = [path for path in self.root.glob("build*/im/*-download")]
        self.sign(self.folder("c", builds, second), "second")
        self.assertNotIn("another key", self.text)
        self.assertEqual({self.public["second"]},
                         {e["manifest"]["key"] for e in self.read(self.root / "c")["regions"] if "build" in e})  # fmt: skip

    def test_somebody_has_changed_the_last_list(self):
        """Regions without a new build come from the server, and would get a signature with the list"""
        first = self.signed("a", [self.build(), self.build("gb-wls", 2026110101)])
        lists = first / "server" / "catalog"
        changed = self.read(first)
        changed["regions"][3]["manifest"]["sha256"] = "0" * 64
        catalog.write(lists / "catalog.json", changed)
        self.refused("changed after it was signed", self.folder, "b", [self.build("gb-wls", 2026120101)], first)
        # with a key of the thief, the owner notices it
        thief = signature.Key(self.keys / "second", PASSWORD)
        (lists / "catalog.json.sig").write_bytes(thief.sign((lists / "catalog.json").read_bytes()))
        (lists / "catalog.json.pub").write_bytes(thief.public)
        folder = self.folder("c", [self.build("gb-wls", 2026120101)], first)
        self.refused("other key", self.sign, folder)
        # and the computer that builds can't change it either
        good = self.signed("d", [self.build(), self.build("gb-wls", 2026110101)])
        folder = self.folder("e", [self.build("gb-wls", 2026120101)], good)
        now = self.read(folder)
        now["regions"][3]["manifest"]["signature"] = "0" * 128
        catalog.write(folder / "server" / "catalog" / "catalog.json", now)
        self.refused("isn't the one of the last list", self.sign, folder)

    def test_command(self):
        """The password comes from the input if there is no keyboard"""
        path = self.root / "new"
        with mock.patch("sys.stdin", io.StringIO(PASSWORD + "\n")):
            text = quiet(publish.make_key, path)
        public = (self.root / "new.pub").read_text().strip()
        self.assertIn(public, text)
        self.assertEqual(public, signature.Key(path, PASSWORD).public.hex())
        self.refused("never replaced", publish.make_key, path)


if __name__ == "__main__":
    unittest.main()
