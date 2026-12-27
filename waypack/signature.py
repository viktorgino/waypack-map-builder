"""Keys and signatures: Ed25519 (RFC 8032), made and checked by the program openssl.

The secret key is a file in the usual format for that (PKCS #8, encrypted with a password). A public key is 32 bytes
and a signature 64, that is what the app reads.

The password goes to openssl through a pipe. So it isn't in the list of programs, in no file and in no variable of the
system.
"""

import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

KEY_SIZE, SIZE = 32, 64
SHORTEST_PASSWORD = 12
# What openssl allows at most, it takes about 0.1 s. Each guess of a thief needs the same time and 16 MB.
SCRYPT = ["-scrypt", "-scrypt_N", "16384", "-scrypt_r", "8", "-scrypt_p", "5", "-v2", "aes-256-cbc"]
# A public key of openssl is these bytes and the 32 of the key itself (RFC 8410)
HEADER = bytes.fromhex("302a300506032b6570032100")


class Wrong(Exception):
    """The message is for the user"""


def _openssl(*command, password=None, data=None):
    """:return: what openssl writes, or None if it fails"""
    # it prints an endless number of questions if there is a terminal and something is wrong with the password
    options = {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL, "start_new_session": True}
    if password is None:
        result = subprocess.run(["openssl", *command], input=data or b"", **options)
        return result.stdout if result.returncode == 0 else None
    read, write = os.pipe()
    try:
        os.write(write, password.encode() + b"\n")
        os.close(write)
        # genpkey and pkcs8 call it the password of the output
        name = "-passout" if command[0] == "pkcs8" else "-passin"
        result = subprocess.run(
            ["openssl", *command, name, f"fd:{read}"], input=data or b"", pass_fds=[read], **options
        )
    finally:
        os.close(read)
    return result.stdout if result.returncode == 0 else None


def check_password(password):
    if len(password) < SHORTEST_PASSWORD:
        raise Wrong(f"The password needs at least {SHORTEST_PASSWORD} characters")
    if len(password.encode()) > 1000 or not password.isprintable():
        raise Wrong("The password can't have control characters or more than 1,000 bytes")


def make(path, password):
    """
    Writes a new secret key, readable for its owner only.

    :return: the public key
    """
    check_password(password)
    plain = _openssl("genpkey", "-algorithm", "ED25519")
    packed = plain and _openssl("pkcs8", "-topk8", *SCRYPT, password=password, data=plain)
    if not packed:
        raise Wrong("openssl can't make a key")
    # never instead of another one: that would be gone
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(packed)
        file.flush()
        os.fsync(file.fileno())
    key = Key(path, password)
    text = b"Is it the right key?"
    if not fits(text, key.sign(text), key.public):
        raise Wrong(f"The new key {path} doesn't work")
    return key.public


def check_file(path):
    """Refuses a secret key that somebody else could have read, or that has no password"""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise Wrong(f"{path} isn't a file")
    status = path.stat()
    if status.st_uid != os.getuid():
        raise Wrong(f"{path} belongs to another user")
    if stat.S_IMODE(status.st_mode) & 0o077:
        raise Wrong(
            f"Other users can read or change {path}. If nobody has done that, say: chmod 600 {path}\n"
            "If the same message comes again, the disk can't store such rights, like most USB sticks. Then copy the "
            "file into your home folder first, and say it there."
        )
    if status.st_size > 10_000:
        raise Wrong(f"{path} isn't a key")
    if b"ENCRYPTED PRIVATE KEY" not in path.read_bytes():
        raise Wrong(f"{path} isn't a key that was made with './publish key', or it has no password")


class Key:
    def __init__(self, path, password):
        check_file(path)
        self._path, self._password = str(path), password
        public = _openssl("pkey", "-in", self._path, "-pubout", "-outform", "DER", password=password)
        if public is None:
            raise Wrong("The password is wrong, or the key is damaged")
        if len(public) != len(HEADER) + KEY_SIZE or not public.startswith(HEADER):
            raise Wrong(f"{path} is another kind of key, not Ed25519")
        self.public = public[len(HEADER) :]

    def sign(self, data):
        with tempfile.NamedTemporaryFile() as file:  # openssl can't read what it signs from a pipe
            file.write(data)
            file.flush()
            command = ["pkeyutl", "-sign", "-rawin", "-inkey", self._path, "-in", file.name]
            ret = _openssl(*command, password=self._password)
        if ret is None or len(ret) != SIZE or not fits(data, ret, self.public):
            raise Wrong("openssl can't sign with this key")
        return ret


def fits(data, signature, public):
    """Whether a signature belongs to the data and the key"""
    if len(signature) != SIZE or len(public) != KEY_SIZE:
        return False
    with tempfile.TemporaryDirectory() as folder:
        names = [f"{folder}/{name}" for name in ("key", "data", "signature")]
        for name, content in zip(names, (HEADER + public, data, signature)):
            Path(name).write_bytes(content)
        command = ["pkeyutl", "-verify", "-pubin", "-keyform", "DER", "-inkey", names[0], "-rawin", "-in", names[1]]
        return _openssl(*command, "-sigfile", names[2]) is not None


def from_hex(text):
    if not re.fullmatch("[0-9a-f]{64}", text):
        raise Wrong(f"'{text}' isn't a public key, that has 64 digits from 0 to f")
    return bytes.fromhex(text)
