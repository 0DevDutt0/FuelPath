"""In-memory station index and the search for stations along a route.

Station coordinates are loaded from the database once per process into numpy arrays. A request
never queries the database: it only does vectorised arithmetic on those arrays.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from planner.errors import StationDataMissing

from .fuel import Candidate
from .geo import MILES_PER_DEGREE_LAT, RouteSample, haversine_miles


@dataclass(frozen=True, slots=True)
class StationRecord:
    id: int
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: Decimal
    lat: float
    lng: float
    location_source: str


@dataclass(frozen=True)
class Corridor:
    """Stations near a route, projected onto it."""

    station_ids: np.ndarray  # indexes into StationIndex.records
    position_miles: np.ndarray  # distance along the route of the nearest route vertex
    offset_miles: np.ndarray  # straight-line distance from the route
    prices: np.ndarray

    def candidates(self, max_offset_miles: float) -> list[Candidate]:
        keep = np.flatnonzero(self.offset_miles <= max_offset_miles)
        return [
            Candidate(
                station=int(self.station_ids[i]),
                position_miles=float(self.position_miles[i]),
                price=float(self.prices[i]),
                offset_miles=float(self.offset_miles[i]),
            )
            for i in keep
        ]


class StationIndex:
    def __init__(self, records: list[StationRecord]):
        self.records = records
        self.lat = np.array([r.lat for r in records], dtype=np.float64)
        self.lng = np.array([r.lng for r in records], dtype=np.float64)
        self.price = np.array([float(r.price) for r in records], dtype=np.float64)
        self._cos_lat = np.cos(np.radians(self.lat))

    def __len__(self) -> int:
        return len(self.records)

    @classmethod
    def from_database(cls) -> StationIndex:
        from planner.models import FuelStation

        rows = FuelStation.objects.order_by("id").values_list(
            "id", "opis_id", "name", "address", "city", "state", "price", "latitude", "longitude", "location_source"
        )
        records = [StationRecord(*row) for row in rows]
        if not records:
            raise StationDataMissing(
                "No fuel stations are loaded. Run `python manage.py migrate` (or `python manage.py load_stations`)."
            )
        return cls(records)

    def corridor(self, sample: RouteSample, max_offset_miles: float, chunk_cells: int = 2_000_000) -> Corridor:
        """Stations within ``max_offset_miles`` of the sampled route, with their position along it."""
        pad_lat = max_offset_miles / MILES_PER_DEGREE_LAT
        # A degree of longitude is shortest (so the padding in degrees is widest) at the highest latitude.
        highest = min(89.0, float(np.abs(sample.lat).max()) + pad_lat)
        pad_lng = pad_lat / np.cos(np.radians(highest))

        # 1. cheap bounding-box filter, 2. coarse grid filter: only stations whose grid cell touches a route cell
        near = np.flatnonzero(
            (self.lat >= sample.lat.min() - pad_lat)
            & (self.lat <= sample.lat.max() + pad_lat)
            & (self.lng >= sample.lng.min() - pad_lng)
            & (self.lng <= sample.lng.max() + pad_lng)
        )
        cell = max(pad_lng, 0.05)  # degrees; one cell of slack on every side covers the corridor width
        route_cells = np.unique(_cell_keys(sample.lat, sample.lng, cell))
        near = near[np.isin(_cell_keys(self.lat[near], self.lng[near], cell, neighbours=True), route_cells).any(axis=0)]

        positions = np.empty(near.size)
        offsets = np.empty(near.size)
        step = max(1, chunk_cells // max(len(sample.lat), 1))
        for begin in range(0, near.size, step):
            chunk = near[begin : begin + step]
            d_lat = self.lat[chunk, None] - sample.lat[None, :]
            d_lng = (self.lng[chunk, None] - sample.lng[None, :]) * self._cos_lat[chunk, None]
            squared = d_lat * d_lat + d_lng * d_lng
            nearest = squared.argmin(axis=1)
            positions[begin : begin + step] = sample.miles[nearest]
            offsets[begin : begin + step] = np.sqrt(squared[np.arange(chunk.size), nearest]) * MILES_PER_DEGREE_LAT

        within = offsets <= max_offset_miles
        ids = near[within]
        return Corridor(
            station_ids=ids,
            position_miles=positions[within],
            offset_miles=offsets[within],
            prices=self.price[ids],
        )

    def median_price_near(self, lat: float, lng: float, count: int) -> float:
        """Median price of the ``count`` stations closest to a point (how the starting tank is priced)."""
        distances = np.asarray(haversine_miles(lat, lng, self.lat, self.lng))
        count = min(count, len(distances))
        nearest = np.argpartition(distances, count - 1)[:count]
        return float(np.median(self.price[nearest]))


def _cell_keys(lat, lng, cell: float, neighbours: bool = False) -> np.ndarray:
    """Integer key of the grid cell of each point; with ``neighbours`` an array of the 9 surrounding cells."""
    row = np.floor(np.asarray(lat) / cell).astype(np.int64)
    col = np.floor(np.asarray(lng) / cell).astype(np.int64)
    if not neighbours:
        return row * 1_000_003 + col
    return np.stack([(row + dr) * 1_000_003 + (col + dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1)])


_lock = threading.Lock()
_index: StationIndex | None = None


def get_station_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                _index = StationIndex.from_database()
    return _index


def reset_station_index() -> None:
    global _index
    _index = None
