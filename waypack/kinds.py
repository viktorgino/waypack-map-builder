"""What a place or a point of interest is: its tag, and the item type of Navit for the symbol

The item types follow profile/rules.txt, the same rules as in the tiles. That file is based on Navit's maptool, so this
is under version 2 of the GNU General Public License only.
"""

import re
from pathlib import Path

RULES = Path(__file__).resolve().parent.parent / "profile" / "rules.txt"

# The first key counts if an object has several of them
KEYS = ("amenity", "shop", "tourism", "leisure", "office", "historic", "railway", "aeroway", "healthcare", "sport",
        "natural", "craft", "emergency")  # fmt: skip
# the name of a coastline is the one of its island, which is a place
NOT_A_DESTINATION = {"natural=tree", "natural=water", "natural=wood", "natural=coastline"}
RAILWAY = {"station", "halt", "tram_stop", "subway_entrance", "level_crossing", "signal_box", "museum"}
# Tourist railways that run. All pieces with the same name become one row.
RAILWAY_LINE = {"narrow_gauge", "funicular", "tram", "light_rail", "preserved"}
GONE = {"no", "vacant", "disused", "abandoned", "closed", "empty", "none"}
UNNAMED = {"amenity=fuel", "amenity=charging_station", "amenity=parking", "amenity=toilets"}

# Many of these are open after midnight, also small shops. For other places "09:00-05:00" is a mistake, somebody meant
# 17:00.
UNTIL_LATE = {f"{key}={value}" for key, values in {
    "amenity": ("bar", "biergarten", "casino", "charging_station", "cinema", "fast_food", "food_court", "gambling",
                "hookah_lounge", "ice_cream", "nightclub", "parking", "parking_entrance", "pub", "restaurant",
                "stripclub", "theatre", "toilets"),
    "leisure": ("adult_gaming_centre", "amusement_arcade", "bowling_alley", "miniature_golf"),
    "shop": ("alcohol", "convenience"),
}.items() for value in values}  # fmt: skip


class ItemTypes:
    def __init__(self):
        self._rules = []
        for line in RULES.read_text(encoding="utf-8").splitlines():
            if line[:2] in ("? ", "n "):  # the ones for points
                _, condition, item = line.split()
                self._rules.append((item, [tuple(tag.split("=", 1)) for tag in condition.split(",")]))

    def of(self, tag, tags):
        """The type of the rule with the most tags that has this one, "" if there is none"""
        key, value = tag.split("=", 1)
        best = (0, "")
        for item, condition in self._rules:
            # "=*" on another tag isn't needed: a peak without a height is a peak
            if (key, value) in condition and all(tags.get(k) == v or v == "*" for k, v in condition):
                if len(condition) > best[0]:
                    best = len(condition), item
        return best[1]

    def of_place(self, place, population):
        """The type has the number of inhabitants in it, as in the tiles"""
        item = self.of(f"place={place}", {"place": place})
        label = re.match("[a-z]+_label", item)
        if not label or not population:
            return item
        step = "0e0"
        for digits in range(8):
            for first in (1, 2, 5):
                if population >= first * 10**digits <= 10**7:
                    step = f"{first}e{digits}"
        return f"{label[0]}_{step}"


def choose_tag(poi):
    """The tag that says best what a point of interest is, or None if it isn't one for the index"""
    tags = poi["tags"]
    is_off = "yes" in (tags.get("disused"), tags.get("abandoned"))
    found = []
    for order, key in enumerate(KEYS):
        value = (tags.get(key) or "").split(";")[0].strip()
        tag = f"{key}={value}"
        if not value or value in GONE or tag in NOT_A_DESTINATION:
            continue
        if key == "railway" and value not in RAILWAY or key == "emergency" and value in ("yes", "designated"):
            continue
        # a church or a ruin that isn't used any more is still something to see
        if is_off and key not in ("historic", "natural") and value not in ("place_of_worship", "grave_yard"):
            continue
        if value == "yes" or tag in ("historic=building", "historic=heritage"):
            level = 4
        elif tag == "tourism=attraction":
            level = 3
        else:
            level = 1 if re.fullmatch("[a-z0-9_:]+", value) else 2
        if tag == "historic=castle":
            # before a park, but not before a hotel
            sights = ("museum", "information", "artwork", "viewpoint", "gallery")
            order = 1.5 if tags.get("tourism") in sights else 2.5
        found.append((level, order, tag))
    if not found:
        return None
    tag = min(found)[2]
    return tag if poi["names"] or poi["house"] or poi["postcode"] or tag in UNNAMED else None


def is_tourist_line(poi):
    railway = poi["tags"].get("railway")
    return bool(poi["names"].get("name")) and (
        railway in RAILWAY_LINE or railway == "rail" and poi["tags"].get("usage") == "tourism"
    )
