"""Load the OPIS price file into the database with approximate station coordinates.

The price file has no coordinates, only a city and state, so each stop is placed at the centroid
of its city (see ``services/places.py``). Rows outside the 50 states + DC (the file contains
Canadian provinces) are skipped, and a truck stop that is listed several times is kept once at its
lowest listed price.
"""

from __future__ import annotations

import csv
import logging
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.db import transaction

from .services.places import US_STATES, PlaceIndex, get_place_index, normalize_place_name

logger = logging.getLogger(__name__)

PRICE_QUANTUM = Decimal("0.001")
REQUIRED_PRICE_COLUMNS = ("OPIS Truckstop ID", "Truckstop Name", "Address", "City", "State", "Retail Price")
OVERRIDE_COLUMNS = ("state", "city", "lat", "lng", "source")


@dataclass(frozen=True)
class StationRow:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: Decimal
    latitude: float
    longitude: float
    location_source: str


@dataclass
class StationBuild:
    stations: list[StationRow]
    rows_read: int = 0
    rows_outside_us: int = 0
    rows_invalid: int = 0  # unreadable truck stop id or price
    duplicate_rows_merged: int = 0
    located_by: Counter = field(default_factory=Counter)
    unlocated: dict[tuple[str, str], int] = field(default_factory=dict)  # (city, state) -> stations


def read_price_rows(path: Path) -> list[dict[str, str]]:
    """The rows of the price file with every value trimmed. Raises ``ValueError`` if a column is missing."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [column for column in REQUIRED_PRICE_COLUMNS if column not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path} is not a fuel price file: missing column(s) {', '.join(missing)}")
        # a row with more fields than the header gets a None key: ignore those extras
        return [{key: (value or "").strip() for key, value in row.items() if isinstance(key, str)} for row in reader]


def read_overrides(path: Path) -> dict[tuple[str, str], tuple[float, float] | None]:
    """``(state, normalised city) -> (lat, lng)``; ``None`` marks a city the geocoder could not find."""
    overrides: dict[tuple[str, str], tuple[float, float] | None] = {}
    if not Path(path).exists():
        return overrides
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            key = (row["state"], normalize_place_name(row["city"]))
            overrides[key] = (float(row["lat"]), float(row["lng"])) if row["lat"] and row["lng"] else None
    return overrides


def append_overrides(path: Path, rows: list[tuple[str, str, str, str, str]]) -> None:
    path = Path(path)
    is_new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        if is_new:
            writer.writerow(OVERRIDE_COLUMNS)
        writer.writerows(rows)


def locate(
    city: str,
    state: str,
    places: PlaceIndex,
    overrides: dict[tuple[str, str], tuple[float, float] | None],
) -> tuple[float, float, str] | None:
    override = overrides.get((state, normalize_place_name(city)))
    if override:  # an "unresolved" marker (None) only records a failed lookup; it never hides a gazetteer match
        return (*override, "override")
    place = places.lookup(city, state)
    if place:
        return place.lat, place.lng, place.source
    place = places.lookup_ignoring_spaces(city, state)
    return (place.lat, place.lng, "spacing") if place else None


def build_stations(
    price_csv: Path | None = None,
    places: PlaceIndex | None = None,
    overrides: dict[tuple[str, str], tuple[float, float] | None] | None = None,
) -> StationBuild:
    """Parse the price file into located stations (no database access)."""
    rows = read_price_rows(Path(price_csv or settings.FUEL_PRICES_CSV))
    places = places or get_place_index()
    overrides = read_overrides(settings.PLACE_OVERRIDES_CSV) if overrides is None else overrides

    build = StationBuild(stations=[], rows_read=len(rows))
    us_rows = [row for row in rows if row["State"].upper() in US_STATES]
    build.rows_outside_us = len(rows) - len(us_rows)

    cheapest: dict[int, tuple[Decimal, dict[str, str]]] = {}
    for row in us_rows:
        try:
            station_id, price = int(row["OPIS Truckstop ID"]), Decimal(row["Retail Price"])
            if not price.is_finite() or price <= 0:
                raise ValueError("price must be a positive number")
        except (ValueError, InvalidOperation):
            logger.warning("Skipping a row with an unreadable id or price: %r", row)
            build.rows_invalid += 1
            continue
        if station_id not in cheapest or price < cheapest[station_id][0]:
            cheapest[station_id] = (price, row)
    build.duplicate_rows_merged = len(us_rows) - build.rows_invalid - len(cheapest)

    located: dict[tuple[str, str], tuple[float, float, str] | None] = {}
    unlocated: Counter = Counter()
    for station_id, (price, row) in sorted(cheapest.items()):
        city, state = row["City"], row["State"].upper()
        if (city, state) not in located:
            located[(city, state)] = locate(city, state, places, overrides)
        where = located[(city, state)]
        if where is None:
            unlocated[(city, state)] += 1
            continue
        lat, lng, source = where
        build.located_by[source] += 1
        build.stations.append(
            StationRow(
                opis_id=station_id,
                name=row["Truckstop Name"],
                address=row["Address"],
                city=city,
                state=state,
                price=price.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_UP),
                latitude=lat,
                longitude=lng,
                location_source=source,
            )
        )
    build.unlocated = dict(unlocated)
    return build


@transaction.atomic
def import_stations(*, model=None, build: StationBuild | None = None, **build_options) -> StationBuild:
    """Replace the stored stations with the ones in the price file."""
    from .models import FuelStation
    from .services.stations import reset_station_index

    model = model or FuelStation
    build = build or build_stations(**build_options)
    model.objects.all().delete()
    model.objects.bulk_create(
        [
            model(
                opis_id=s.opis_id,
                name=s.name,
                address=s.address,
                city=s.city,
                state=s.state,
                price=s.price,
                latitude=s.latitude,
                longitude=s.longitude,
                location_source=s.location_source,
            )
            for s in build.stations
        ],
        batch_size=1000,
    )
    reset_station_index()
    logger.info("Imported %d fuel stations (%d without a location)", len(build.stations), len(build.unlocated))
    return build
