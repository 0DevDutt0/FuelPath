"""Shared test helpers: polyline encoder, synthetic routes/stations and a fake HTTP session."""

from __future__ import annotations

import math
from decimal import Decimal

import requests

from planner.services.stations import StationIndex, StationRecord

METERS_PER_MILE = 1609.344
MILES_PER_DEGREE = 69.0905


def encode_polyline(points, precision: int = 6) -> str:
    """Reference polyline encoder (Google's algorithm), used to build route fixtures."""
    factor = 10**precision
    out: list[str] = []
    previous_lat = previous_lng = 0
    for lat, lng in points:
        lat_i, lng_i = round(lat * factor), round(lng * factor)
        for delta in (lat_i - previous_lat, lng_i - previous_lng):
            value = ~(delta << 1) if delta < 0 else delta << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        previous_lat, previous_lng = lat_i, lng_i
    return "".join(out)


def lng_at(mile: float, lat: float = 40.0, lng0: float = -100.0) -> float:
    """Longitude reached after driving ``mile`` miles east along a parallel."""
    return lng0 + mile / (MILES_PER_DEGREE * math.cos(math.radians(lat)))


def straight_route(
    start=(40.0, -100.0), miles_east: float = 1000.0, step_miles: float = 5.0
) -> list[tuple[float, float]]:
    """A west-to-east route along one parallel with a vertex every ``step_miles`` miles."""
    lat0, lng0 = start
    count = int(miles_east / step_miles)
    return [(lat0, lng_at(i * step_miles, lat0, lng0)) for i in range(count + 1)]


def make_index(stations) -> StationIndex:
    """``stations``: iterable of ``(lat, lng, price)``."""
    records = [
        StationRecord(
            id=i,
            opis_id=1000 + i,
            name=f"TEST STOP {i}",
            address=f"I-70, EXIT {i}",
            city=f"Town {i}",
            state="KS",
            price=Decimal(str(price)),
            lat=lat,
            lng=lng,
            location_source="place",
        )
        for i, (lat, lng, price) in enumerate(stations)
    ]
    return StationIndex(records)


def stations_on_route(
    *mile_price_pairs, lat: float = 40.0, offset_lat: float = 0.0, lng0: float = -100.0
) -> StationIndex:
    """Stations placed along ``straight_route()`` at the given ``(mile, price)`` pairs."""
    return make_index((lat + offset_lat, lng_at(mile, lat, lng0), price) for mile, price in mile_price_pairs)


def osrm_body(points, miles: float) -> dict:
    return {
        "code": "Ok",
        "routes": [
            {
                "distance": miles * METERS_PER_MILE,
                "duration": miles / 60 * 3600,  # 60 mph
                "geometry": encode_polyline(points, 6),
            }
        ],
        "waypoints": [],
    }


class FakeResponse:
    def __init__(self, body=None, status_code: int = 200):
        self._body, self.status_code = body, status_code

    def json(self):
        if self._body is None:
            raise ValueError("no JSON body")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    """Stands in for ``requests.Session``; ``handler(url, params)`` returns a response or an exception to raise."""

    def __init__(self, handler):
        self.handler = handler
        self.requests: list[tuple[str, dict | None]] = []

    def get(self, url, params=None, timeout=None):
        self.requests.append((url, params))
        result = self.handler(url, params)
        if isinstance(result, Exception):
            raise result
        return result
