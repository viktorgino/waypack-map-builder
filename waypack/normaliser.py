"""The words of a name as they are in the search index, version 1 of the rules (chapter 5 of the format).

Navit does the same with what somebody types (`navit/core/text_normaliser.cpp`). If only one character is treated
in another way, a name isn't found. So the tests compare every character of Unicode with the results of Navit.
"""

import re
import unicodedata

VERSION = 1

MAX_LENGTH = 1000  # units of UTF-16

# Marks that can be left out when a word is written. Others belong to the word, like the vowels of Hindi and Thai.
ACCENTS = (
    (0x0300, 0x036F), (0x0483, 0x0489), (0x0591, 0x05BD), (0x05BF, 0x05BF), (0x05C1, 0x05C2), (0x05C4, 0x05C5),
    (0x05C7, 0x05C7), (0x064B, 0x0652), (0x0670, 0x0670), (0x1AB0, 0x1AFF), (0x1DC0, 0x1DFF), (0x20D0, 0x20FF),
    (0xFE00, 0xFE0F), (0xFE20, 0xFE2F), (0xE0100, 0xE01EF),
)  # fmt: skip

# The scripts of the languages without spaces between their words, and Korean
WITHOUT_SPACES = (
    (0x0E00, 0x0EFF), (0x1000, 0x109F), (0x1780, 0x17FF), (0x2E80, 0x2FDF), (0x3005, 0x3007), (0x3040, 0x30FF),
    (0x31F0, 0x31FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xAA60, 0xAA7F), (0xAC00, 0xD7AF), (0xF900, 0xFAFF),
    (0x20000, 0x3FFFF),
)  # fmt: skip

APOSTROPHES = "'`\u2018\u2019\u201b\u2032\u055a\u05f3" + "".join(map(chr, range(0x02B9, 0x02C0)))
TATWEEL = "\u0640"
ALEF = "\u0627"

# Unicode doesn't take these letters apart, although people type the simple ones instead
LETTERS = {
    "ß": "ss", "ẞ": "ss", "ł": "l", "ø": "o", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe", "ı": "i", "ħ": "h",
    "\u0629": "\u0647", "\u0649": "\u064a", "\u0671": ALEF,
}  # fmt: skip


def _is_in(ranges, character):
    code = ord(character)
    return any(first <= code <= last for first, last in ranges)


def _character_class(ranges):
    return "".join(f"{chr(first)}-{chr(last)}" for first, last in ranges)


_accents = re.compile(f"[{_character_class(ACCENTS)}{re.escape(APOSTROPHES)}{TATWEEL}]")
_alef = re.compile(f"{ALEF}[\u0653-\u0655]+")  # madda and hamza were a part of the alef before
_letters = str.maketrans(LETTERS)
_runs = re.compile(f"[{_character_class(WITHOUT_SPACES)}]+|[^{_character_class(WITHOUT_SPACES)}]+")


# Characters that came with Unicode 15.1 and later. Python knows them from version 3.13 on, the index doesn't.
_NEWER = ((0x2FFC, 0x2FFF), (0x31EF, 0x31EF), (0x2EBF0, 0x2EE5D))


def _known(character):
    """Replaces what isn't a character, half of one, or newer than Unicode 15.0"""
    if unicodedata.category(character) in ("Cn", "Cs") or _is_in(_NEWER, character):
        return " "
    return "'" if character == "´" else character  # an accent without a letter, it would become a space


def _case_folded(text):
    # Qt only replaces a character with one other character
    return "".join(c.casefold() if len(c.casefold()) == 1 else c for c in text)


def words(text):
    """The words of a text as a list. It only has letters, marks and digits, nothing that SQLite could misunderstand."""
    text = text or ""
    if text.isascii():
        text = text[:MAX_LENGTH].lower().replace("'", "").replace("`", "")
        return re.findall("[a-z0-9]+", text)
    if len(text) * 2 > MAX_LENGTH:
        text = text.encode("utf-16-le", "surrogatepass")[: 2 * MAX_LENGTH].decode("utf-16-le", "surrogatepass")
    # Qt drops the mark for the order of the bytes when it converts a text
    text = "".join(map(_known, text.replace("\ufeff", "")))
    text = _case_folded(unicodedata.normalize("NFKD", text))
    # the marks of an alef only disappear if they follow it directly, or after an accent that was left out
    text = _alef.sub(ALEF, _accents.sub("", text)).translate(_letters)
    text = unicodedata.normalize("NFC", text)
    text = "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text)
    ret = []
    for word in text.split():
        if all(unicodedata.category(c)[0] == "M" for c in word):
            continue
        for run in _runs.findall(word):
            if len(run) == 1 or not _is_in(WITHOUT_SPACES, run[0]):
                ret.append(run)
            else:
                ret += [run[i : i + 2] for i in range(len(run) - 1)]
    return ret


def normalised(text):
    """The words with spaces between them. Two names are the same if this is the same."""
    return " ".join(words(text))
