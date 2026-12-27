"""Keys and signatures. Each secret key here is made while this runs, there is none in the repository."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from waypack import signature

PASSWORD = "four invented words here"


class Keys(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def refused(self, message, function, *arguments):
        with self.assertRaisesRegex(signature.Wrong, message):
            function(*arguments)

    def test_file(self):
        path = self.root / "key"
        public = signature.make(path, PASSWORD)
        self.assertEqual(0o600, path.stat().st_mode & 0o777)
        self.assertNotIn(PASSWORD.encode(), path.read_bytes())
        with self.assertRaises(FileExistsError):
            signature.make(path, PASSWORD)
        self.refused("password is wrong", signature.Key, path, "another password")
        self.refused("password is wrong", signature.Key, path, "")
        key = signature.Key(path, PASSWORD)
        self.assertEqual(public, key.public)
        self.assertEqual(key.sign(b"text"), key.sign(b"text"))
        self.assertTrue(signature.fits(b"text", key.sign(b"text"), public))
        self.assertFalse(signature.fits(b"Text", key.sign(b"text"), public))
        path.chmod(0o640)
        self.refused("Other users", signature.Key, path, PASSWORD)
        path.chmod(0o600)
        (self.root / "link").symlink_to(path)
        self.refused("isn't a file", signature.Key, self.root / "link", PASSWORD)
        self.refused("at least 12", signature.make, self.root / "short", "short")
        self.assertFalse((self.root / "short").exists())

    def test_key_without_a_password_or_of_another_kind(self):
        path = self.root / "plain"
        for command in (["genpkey", "-algorithm", "ED25519"],
                        ["genpkey", "-algorithm", "X25519", "-aes256", "-pass", f"pass:{PASSWORD}"]):  # fmt: skip
            path.write_bytes(subprocess.run(["openssl", *command], stdout=subprocess.PIPE, check=True).stdout)
            path.chmod(0o600)
            self.refused("has no password|another kind", signature.Key, path, PASSWORD)

    def test_known_signature(self):
        """The second example of RFC 8032, chapter 7.1, only its public parts"""
        public = "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
        signed = ("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
                  "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")  # fmt: skip
        self.assertTrue(signature.fits(b"\x72", bytes.fromhex(signed), bytes.fromhex(public)))
        self.assertFalse(signature.fits(b"\x73", bytes.fromhex(signed), bytes.fromhex(public)))


if __name__ == "__main__":
    unittest.main()
