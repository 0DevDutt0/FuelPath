"""Offline US place gazetteer: name normalisation and ``(city, state) -> coordinates`` lookup.

The lookup table is built from the US Census Bureau gazetteer files (places and county
subdivisions) by ``manage.py build_places`` and shipped as ``data/us_places.csv``. It resolves
"City, ST" input and the cities in the fuel price file without any network call.
"""

from __future__ import annotations

import csv
import re
import threading
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

US_STATE_NAMES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL",
    "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
    "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}  # fmt: skip
US_STATES = frozenset(US_STATE_NAMES.values())

_ABBREVIATIONS = {"ST": "SAINT", "STE": "SAINTE", "FT": "FORT", "MT": "MOUNT", "PT": "POINT"}
# The Census appends the legal status to a place's name ("Boise City city", "Mount Jackson town").
_LEGAL_SUFFIX = re.compile(
    r"\s+(?:city and borough|city and county|consolidated government|metropolitan government"
    r"|metro government|unified government|urban county|county government|municipality|borough"
    r"|village|town|city|cdp|charter township|township|plantation|corporation|comunidad|zona urbana|ccd)"
    r"(?:\s*\(balance\))?$",
    re.IGNORECASE,
)
_COUNTRY_SUFFIX = re.compile(r"[\s,]*\b(?:USA|U\.S\.A\.|US|U\.S\.|UNITED STATES(?: OF AMERICA)?)\s*$", re.IGNORECASE)
_ZIP_SUFFIX = re.compile(r"[\s,]+\d{5}(?:-\d{4})?\s*$")


def normalize_place_name(name: str) -> str:
    """Upper-case, ASCII, punctuation-free form used as the lookup key ("St. Louis" -> "SAINT LOUIS")."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = text.upper().replace("&", " AND ")
    text = re.sub(r"[.'`]", "", text)
    text = re.sub(r"[-/,()]", " ", text)
    return " ".join(_ABBREVIATIONS.get(token, token) for token in text.split())


def strip_legal_suffix(name: str) -> str:
    return _LEGAL_SUFFIX.sub("", name.strip(), count=1)


def split_city_state(text: str) -> tuple[str, str] | None:
    """Parse "City, ST", "City, State Name", "City ST" (optionally followed by a ZIP / "USA")."""
    cleaned = _ZIP_SUFFIX.sub("", _COUNTRY_SUFFIX.sub("", text.strip())).strip(" ,")
    if "," in cleaned:
        city, _, state = cleaned.rpartition(",")
    else:
        match = re.match(r"^(.*\S)\s+([A-Za-z]{2})$", cleaned)
        if not match:
            return None
        city, state = match.groups()
    city, state = city.strip(), state.strip().upper()
    if len(state) != 2:
        state = US_STATE_NAMES.get(state, "")
    if not city or state not in US_STATES or any(ch.isdigit() for ch in city):
        return None  # street addresses etc. go to the geocoder
    return city, state


@dataclass(frozen=True, slots=True)
class Place:
    lat: float
    lng: float
    source: str  # place | cousub | alias


class PlaceIndex:
    def __init__(self, table: dict[tuple[str, str], Place]):
        self._table = table
        self._without_spaces: dict[tuple[str, str], Place] | None = None

    def __len__(self) -> int:
        return len(self._table)

    def lookup(self, city: str, state: str) -> Place | None:
        return self._table.get((state.upper(), normalize_place_name(city)))

    def lookup_ignoring_spaces(self, city: str, state: str) -> Place | None:
        """Like :meth:`lookup`, but "Mc Calla" matches "McCalla" and "La Salle" matches "LaSalle".

        Deliberately not a fuzzy match: "Middleton" and "Middletown" are different places.
        """
        if self._without_spaces is None:
            self._without_spaces = {}
            for (state_code, key), place in self._table.items():
                self._without_spaces.setdefault((state_code, key.replace(" ", "")), place)
        return self._without_spaces.get((state.upper(), normalize_place_name(city).replace(" ", "")))

    @classmethod
    def from_csv(cls, path: Path) -> PlaceIndex:
        with open(path, newline="", encoding="utf-8") as handle:
            table = {
                (row["state"], row["key"]): Place(float(row["lat"]), float(row["lng"]), row["source"])
                for row in csv.DictReader(handle)
            }
        return cls(table)


_index_lock = threading.Lock()
_index: PlaceIndex | None = None


def get_place_index() -> PlaceIndex:
    """The shared index, loaded once from ``settings.PLACES_CSV``."""
    global _index
    if _index is None:
        with _index_lock:
            if _index is None:
                from django.conf import settings

                _index = PlaceIndex.from_csv(Path(settings.PLACES_CSV))
    return _index


def reset_place_index() -> None:
    global _index
    _index = None


# --------------------------------------------------------------------------------------
# Building the lookup table from the Census gazetteer files
# --------------------------------------------------------------------------------------
def read_gazetteer(lines: Iterable[str]) -> Iterator[dict[str, str]]:
    """Parse a pipe-delimited Census gazetteer file into dicts keyed by (trimmed) column name."""
    reader = csv.reader(lines, delimiter="|")
    header = [column.strip() for column in next(reader)]
    for values in reader:
        if values:
            yield dict(zip(header, (value.strip() for value in values), strict=False))


def build_place_rows(
    places: Iterable[dict[str, str]], subdivisions: Iterable[dict[str, str]]
) -> list[tuple[str, str, float, float, str]]:
    """Merge Census place and county-subdivision records into ``(state, key, lat, lng, source)`` rows.

    When several records share a name, incorporated places beat statistical ones (CDPs), places
    beat county subdivisions, and the larger area wins ties. Alternate names ("Boise City" ->
    "Boise", "Lexington-Fayette" -> "Lexington") only fill gaps.
    """
    best: dict[tuple[str, str], tuple[tuple, float, float, str]] = {}

    def offer(state: str, key: str, rank: tuple, lat: float, lng: float, source: str) -> None:
        current = best.get((state, key))
        if key and (current is None or rank < current[0]):
            best[(state, key)] = (rank, lat, lng, source)

    for source, order, records in (("place", 0, places), ("cousub", 1, subdivisions)):
        for record in records:
            state = record["USPS"]
            if state not in US_STATES:
                continue
            base = strip_legal_suffix(record["NAME"])
            lat, lng = float(record["INTPTLAT"]), float(record["INTPTLONG"])
            quality = (0 if record["FUNCSTAT"] == "A" else 1, -float(record.get("ALAND_SQMI") or 0))
            offer(state, normalize_place_name(base), (order, *quality), lat, lng, source)
            alternates = []
            if re.search(r"[-/]", base):
                alternates.append(re.split(r"[-/]", base)[0])
            if base.upper().endswith(" CITY") and len(base) > 5:
                alternates.append(base[:-5])
            for alternate in alternates:
                offer(state, normalize_place_name(alternate), (order + 2, *quality), lat, lng, "alias")

    return sorted((state, key, lat, lng, source) for (state, key), (_, lat, lng, source) in best.items())


def write_place_rows(rows: Iterable[tuple[str, str, float, float, str]], path: Path) -> int:
    count = 0
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["state", "key", "lat", "lng", "source"])
        for state, key, lat, lng, source in rows:
            writer.writerow([state, key, f"{lat:.5f}", f"{lng:.5f}", source])
            count += 1
    return count
