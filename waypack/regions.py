"""The list of regions in regions/regions.json, and what each region has in its own folder"""

import json
from dataclasses import dataclass
from pathlib import Path

import shapely
import shapely.geometry

FOLDER = Path(__file__).resolve().parent.parent / "regions"


@dataclass(frozen=True)
class Region:
    id: str
    name: dict  # by language
    countries: list  # ISO 3166-1 alpha-2, the main one first
    languages: list  # BCP 47, the main one first
    timezones: list  # names of the IANA, the most common one first
    extract: str  # where to get the newest data
    outline_relation: int  # the relation of OpenStreetMap that outline.geojson was made of
    routing_group: int  # 1 to 99, its own for each region, until several are cut from one build of routing data
    junction: str  # the word for a numbered exit of a motorway in the main language
    country_names: dict
    drives_on: str
    limits: str  # the unit on the signs with speed limits, mph or km/h
    postcode: str  # what a postcode of the main country looks like, a regular expression
    routing_timezones: list  # the same as timezones, but with the names that Valhalla knows
    parent: str | None = None  # the group above it in the list, if there is one

    @property
    def shown_languages(self):
        """The languages in which the map has names. Everybody can read the English ones."""
        return list(dict.fromkeys([*self.languages, "en"]))

    @property
    def shown_names(self):
        """The tags with the names that somebody in the region uses, after `name`"""
        return [f"name:{language}" for language in self.shown_languages]

    @property
    def folder(self):
        return FOLDER / self.id

    def outline(self):
        """Where the map is complete, in degrees, as the manifest has it. It is made by outline.py."""
        with open(self.folder / "outline.geojson", encoding="utf-8") as file:
            return shapely.geometry.shape(json.load(file))

    def checks(self):
        """Known towns, addresses and routes, and the sizes to compare with"""
        with open(self.folder / "checks.json", encoding="utf-8") as file:
            return json.load(file)

    def known(self):
        """Addresses, postcodes, junctions, stations and others that a map has to find, from other sources"""
        with open(self.folder / "known.json", encoding="utf-8") as file:
            return json.load(file)


def load():
    """The whole list as it is in the file"""
    with open(FOLDER / "regions.json", encoding="utf-8") as file:
        return json.load(file)


def find(region_id):
    data = load()
    for entry in data["regions"]:
        if entry["id"] == region_id:
            countries = [data["countries"][code] for code in entry["countries"]]
            return Region(
                **entry,
                country_names={code: data["countries"][code]["name"] for code in entry["countries"]},
                drives_on=countries[0]["drives_on"],
                limits=countries[0]["limits"],
                postcode=countries[0]["postcode"],
                # The IANA has only one entry for zones with the same time since 1970, the other names are links to it.
                # Valhalla stops with an error for some of them.
                routing_timezones=[data["timezone_links"].get(name, name) for name in entry["timezones"]],
            )
    known = ", ".join(entry["id"] for entry in data["regions"])
    raise SystemExit(f"'{region_id}' isn't in regions/regions.json. Known regions: {known}")
