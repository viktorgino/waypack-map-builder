"""No file for a GitHub release is too large. The large files here are only pretended, they need no space."""

import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from waypack import manifest
from waypack.package import check_download, waypack_size


class Sizes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def files(self, **sizes):
        for name, size in sizes.items():
            with open(self.folder / name, "wb") as file:
                file.truncate(size)
        return [self.folder / name for name in sizes]

    def test_size_of_the_single_file(self):
        """As the program tar makes it"""
        for sizes in ((), (0,), (1, 512, 513), (10_240, 9_000, 123_456), (3_000,) * 17):
            files = [("manifest.json.sig", 64), *((f"part{i}", size) for i, size in enumerate(sizes))]
            path = self.folder / "all.waypack"
            with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as tar:
                for name, size in files:
                    entry = tarfile.TarInfo(name)
                    entry.size = size
                    tar.addfile(entry, io.BytesIO(bytes(size)))
            self.assertEqual(path.stat().st_size, waypack_size(sizes))

    def test_one_file(self):
        with self.assertRaisesRegex(SystemExit, "routing has 2,000,000,000 bytes"):
            check_download(self.files(tiles=5, routing=2_000_000_000))

    def test_all_together(self):
        """Each file is small enough, but not the one with all of them"""
        with self.assertRaisesRegex(SystemExit, "the .waypack file with all parts has 2,000,005,120 bytes"):
            check_download(self.files(tiles=1_200_000_000, search=100_000_000, routing=700_000_000))
        # the files alone would fit, the headers around them don't
        with self.assertRaises(SystemExit):
            check_download(self.files(tiles=1_999_995_000, search=1000))

    def test_enough_space(self):
        self.assertIsNone(check_download(self.files(tiles=1_200_000_000, routing=518_000_000)))
        self.assertRegex(check_download(self.files(tiles=1_200_000_000, routing=701_000_000)), "^Warning: .* 1,901,0")
        self.assertIsNotNone(check_download(self.files(tiles=1_999_987_200, search=10)))

    def test_stops_after_the_compression(self):
        """Not after the checksums and the other parts, they take minutes for such files"""
        self.files(**{"search.sqlite": 10, "tiles.pmtiles": 1_900_000_000})
        downloads = self.folder / "download"
        downloads.mkdir()
        (self.folder / "tiles.pmtiles").rename(downloads / "tiles.pmtiles")

        def compress(source, target):
            with open(target, "wb") as file:
                file.truncate(100_000_000)

        with mock.patch.object(manifest, "compress", compress), mock.patch.object(manifest, "sha256") as checksum:
            with self.assertRaisesRegex(SystemExit, "too large"):
                manifest.part("search", self.folder, downloads)
        checksum.assert_not_called()


if __name__ == "__main__":
    unittest.main()
