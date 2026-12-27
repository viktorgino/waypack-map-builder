"""The names of the files of a package, chapter 1 of the format, and how large they may be, chapter 11"""

import hashlib
import math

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


def hash_of(data):
    return hashlib.sha256(data).hexdigest()


# The maps are offered as files of a GitHub release. So each file of the download has to be smaller than this, and also
# the single file for copying (.waypack) that has all of them.
TOO_LARGE, NEARLY_TOO_LARGE = 2_000_000_000, 1_900_000_000
SIGNATURE_SIZE = 64
TAR_BLOCK, TAR_RECORD = 512, 20 * 512


def waypack_size(sizes):
    """
    The size of a .waypack file with files of these sizes and the signature. It is a plain tar: each file has a header
    and fills its last block, two empty blocks are the end, and everything together fills its last record.
    """
    blocks = 2 + sum(1 + math.ceil(size / TAR_BLOCK) for size in (*sizes, SIGNATURE_SIZE))
    return math.ceil(blocks * TAR_BLOCK / TAR_RECORD) * TAR_RECORD


def check_download(files):
    """
    Stops if a file of the download is too large, or all of them together. More files can only make it worse, so this
    doesn't have to wait until all are there.

    :return: a warning if there isn't much space left, otherwise None
    """
    sizes = [(path.name, path.stat().st_size) for path in files]
    sizes.append(("the .waypack file with all parts", waypack_size([size for _, size in sizes])))
    name, size = next((entry for entry in sizes if entry[1] >= TOO_LARGE), sizes[-1])
    if size >= TOO_LARGE:
        raise SystemExit(
            f"The map is too large: {name} has {size:,} bytes, and it has to be smaller than {TOO_LARGE:,}, because "
            "maps are offered as files of a GitHub release. Split the region into several ones, each with its own entry "
            "in regions/regions.json, its own outline and its own extract."
        )
    if size > NEARLY_TOO_LARGE:
        return f"Warning: {name} has {size:,} bytes. From {TOO_LARGE:,} on there is no map, the region has to be split."
    return None
