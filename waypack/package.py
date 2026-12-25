"""The names of the files of a package, chapter 1 of the format"""

import hashlib

MANIFEST = "manifest.json"
VARIANT = "car"
PARTS = {"tiles": "tiles.pmtiles", "search": "search.sqlite", "routing": "routing.tar"}
DOWNLOADS = {  # by part: the name, and how it is compressed
    "tiles": ("tiles.pmtiles", "none"),
    "search": ("search.sqlite.zst", "zstd"),
    "routing": (f"routing-{VARIANT}.tar.zst", "zstd"),
}


def sha256(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
