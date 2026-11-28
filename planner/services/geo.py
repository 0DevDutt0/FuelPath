"""Geometry helpers: distances, polyline decoding, route sampling and simplification."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_DEGREE_LAT = EARTH_RADIUS_MILES * np.pi / 180.0  # ~69.09
METERS_PER_MILE = 1609.344

# (lat_min, lat_max, lng_min, lng_max) boxes that roughly enclose the 50 states. They are
# deliberately generous: they reject "clearly not in the USA" input for raw coordinates, while
# text input is validated by the geocoder itself.
_US_BOXES = (
    (24.3, 49.7, -125.2, -66.8),  # contiguous states
    (51.0, 71.7, -180.0, -129.0),  # Alaska
    (18.7, 22.4, -160.7, -154.6),  # Hawaii
)


def in_united_states(lat: float, lng: float) -> bool:
    return any(lo_lat <= lat <= hi_lat and lo_lng <= lng <= hi_lng for lo_lat, hi_lat, lo_lng, hi_lng in _US_BOXES)


def haversine_miles(lat1, lng1, lat2, lng2):
    """Great-circle distance in miles. Works on scalars and (broadcastable) numpy arrays."""
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((phi2 - phi1) / 2.0) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(np.radians(lng2 - lng1) / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def decode_polyline(encoded: str, precision: int = 6) -> np.ndarray:
    """Decode an encoded polyline (Google / OSRM format) into an ``(n, 2)`` array of ``[lat, lng]``.

    Fully vectorised: a cross-country route has ~30k vertices and a Python loop would cost tens of ms.
    """
    if not encoded:
        raise ValueError("empty polyline")
    chars = np.frombuffer(encoded.encode("ascii"), dtype=np.uint8).astype(np.int64) - 63
    if chars.min() < 0 or chars.max() > 63:
        raise ValueError("polyline contains invalid characters")
    ends = np.flatnonzero((chars & 0x20) == 0)  # the last 5-bit chunk of every number
    if ends.size == 0 or ends[-1] != chars.size - 1 or ends.size % 2:
        raise ValueError("truncated polyline")
    starts = np.concatenate(([0], ends[:-1] + 1))
    number_of_chunk = np.repeat(np.arange(ends.size), ends - starts + 1)
    shifts = 5 * (np.arange(chars.size) - starts[number_of_chunk])
    zigzag = np.add.reduceat((chars & 0x1F) << shifts, starts)
    deltas = np.where(zigzag & 1, ~(zigzag >> 1), zigzag >> 1)
    return np.cumsum(deltas.reshape(-1, 2), axis=0) / 10.0**precision


@dataclass(frozen=True)
class RouteSample:
    """The route thinned to roughly one vertex per ``spacing`` miles, used for the corridor search."""

    lat: np.ndarray
    lng: np.ndarray
    miles: np.ndarray  # distance from the start of the route


@dataclass(frozen=True)
class RouteGeometry:
    points: np.ndarray  # (n, 2) lat, lng
    miles: np.ndarray  # (n,) cumulative distance from the start

    @classmethod
    def from_points(cls, points: np.ndarray, total_miles: float | None = None) -> RouteGeometry:
        """Build from vertices; ``total_miles`` (the provider's road distance) rescales the haversine sum."""
        if len(points) < 2:
            raise ValueError("a route needs at least two points")
        segments = haversine_miles(points[:-1, 0], points[:-1, 1], points[1:, 0], points[1:, 1])
        miles = np.concatenate(([0.0], np.cumsum(segments)))
        if total_miles and miles[-1] > 0:
            miles = miles * (total_miles / miles[-1])
        return cls(points=points, miles=miles)

    @property
    def total_miles(self) -> float:
        return float(self.miles[-1])

    def sample(self, spacing_miles: float) -> RouteSample:
        targets = np.arange(0.0, self.total_miles, spacing_miles)
        picked = np.unique(np.append(np.searchsorted(self.miles, targets), len(self.miles) - 1))
        picked = np.clip(picked, 0, len(self.miles) - 1)
        return RouteSample(lat=self.points[picked, 0], lng=self.points[picked, 1], miles=self.miles[picked])

    def simplified_lng_lat(self, max_points: int, tolerance_degrees: float = 0.0004) -> np.ndarray:
        """Douglas-Peucker simplification as ``(m, 2)`` ``[lng, lat]`` (GeoJSON order), ``m <= max_points``.

        The tolerance (0.0004 degrees is ~45 m) is widened until the result fits ``max_points``.
        """
        lng_lat = np.ascontiguousarray(self.points[:, ::-1])
        if len(lng_lat) <= max_points:
            return lng_lat
        line = shapely.LineString(lng_lat)
        result = lng_lat
        for _ in range(30):
            result = np.asarray(shapely.simplify(line, tolerance_degrees, preserve_topology=False).coords)
            if len(result) <= max_points:
                break
            tolerance_degrees *= 1.5
        return result
