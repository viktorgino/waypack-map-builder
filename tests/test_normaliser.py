"""Compares the normaliser with the results of Navit: tests/normaliser*.txt are copies of its files for the tests"""

import hashlib
import re
import unicodedata
import unittest
from pathlib import Path

from waypack import normaliser

HERE = Path(__file__).parent


def unescape(text):
    return re.sub(r"\\u([0-9A-Fa-f]{4})|\\U([0-9A-Fa-f]{8})", lambda m: chr(int(m[1] or m[2], 16)), text)


class Normaliser(unittest.TestCase):
    def test_names(self):
        for line in (HERE / "normaliser.txt").read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                continue
            text, _, expected = line.partition(" =>")
            self.assertEqual(normaliser.normalised(unescape(text)), expected.strip(), line)

    @unittest.skipIf(unicodedata.unidata_version < "15", "Python with an old Unicode")
    def test_all_characters(self):
        """The file has a hash for each 4096 characters"""
        lines = []
        for first in list(range(0, 0x40000, 0x1000)) + list(range(0xE0000, 0x110000, 0x1000)):
            digest, letters = hashlib.sha1(), 0
            for code in range(first, first + 0x1000):
                words = normaliser.words(f"a{chr(code)}b")
                if words != ["a", "b"]:
                    digest.update(f"{code:x} {' '.join(words)}\n".encode())
                    letters += 1
            if letters:
                lines.append(f"{first:05x} {letters} {digest.hexdigest()}")
        self.assertEqual(lines, (HERE / "normaliser_characters.txt").read_text().split("\n")[: len(lines)])

    def test_length(self):
        self.assertEqual(normaliser.words("A" * 1500), ["a" * 1000])


if __name__ == "__main__":
    unittest.main()
