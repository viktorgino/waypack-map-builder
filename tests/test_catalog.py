"""The list of all maps has to be one that the app accepts"""

import unittest

from waypack import catalog
from waypack.check_package import Refused


class List(unittest.TestCase):
    def entry(self, **more):
        manifest_of = {"url": "../im-2026010101/manifest.json", "size": 5, "sha256": "0" * 64}
        return {"region": "im", "name": {"en": "Isle of Man"}, "build": 2026010101, "bounds": [-4.9, 54, -4.3, 54.5],
                "min_navit": "0.6.0", "manifest": manifest_of | more.pop("manifest", {}),
                "kinds": [{"kind": "car", "download": 1, "installed": 1}]} | more  # fmt: skip

    def list(self, *entries, **more):
        return {"format": "waypack-catalog", "version": "1.0", "number": 1, "created": "2026-01-01T00:00:00Z",
                "regions": list(entries)} | more  # fmt: skip

    def test_rules_of_the_app(self):
        catalog.check(self.list(self.entry()))
        group = {"region": "europe", "name": {"en": "Europe"}}
        catalog.check(self.list(group, self.entry(parent="europe")))
        wrong = [
            self.list(self.entry(), number=0), self.list(self.entry(), number=True), self.list(self.entry(), maker=""),
            self.list(self.entry(), created="today"), self.list(self.entry(), self.entry()),
            self.list(self.entry(), format="waypack"), self.list(self.entry(parent="gb")),
            self.list(group | {"parent": "europe"}, self.entry()), self.list(self.entry(region="con")),
            self.list(self.entry(region="IM")), self.list(self.entry(name={"gv": "Mannin"})),
            self.list(self.entry(name={"en": "a\nb"})), self.list(self.entry(build=20260101)),
            self.list(self.entry(bounds=[-4.9, 55, -4.3, 54.5])), self.list(self.entry(bounds=[0, 0, 0, 91])),
            self.list(self.entry(kinds=[])), self.list(self.entry(kinds=[{"kind": "none", "download": 1, "installed": 1}])),
            self.list(self.entry(min_navit="new")), self.list(self.entry(), removed=["im"]),
            self.list(self.entry(), removed={"im": {"build": 1, "sha256": "0" * 64}}),
            *(self.list(self.entry(manifest=change)) for change in (
                {"url": "http://example.org/im-2026010101/manifest.json"}, {"url": "../other/manifest.json"},
                {"url": "https://a:b@example.org/im-2026010101/manifest.json"}, {"size": 1_000_001}, {"sha256": "0"},
                {"url": "../im-2026010101/manifest.json?a=b"}, {"signature": "00"}, {"key": "Z" * 64})),
        ]  # fmt: skip
        for case in wrong:
            with self.subTest(case), self.assertRaises(Refused):
                catalog.check(case)


if __name__ == "__main__":
    unittest.main()
