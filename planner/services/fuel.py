"""Cost-optimal fuel-stop planning along a route.

Model
-----
* The vehicle leaves the start with a full tank, good for ``range_miles`` of driving.
* Fuel can only be bought at candidate stations; every station has a single price.
* The goal is the cheapest plan, where a plan costs the fuel it buys plus ``stop_penalty`` dollars
  per stop. The penalty stands for the driver's time and the detour. Without it the cheapest plan
  stops at every station along a stretch where prices drift upwards, to save a few cents a gallon.
  The penalty is only used to compare plans; it is never part of the money reported to the user.

How it works
------------
Dynamic programming over the fuel left in the tank, in whole miles of range (so 501 levels for a
500-mile tank). Stations are visited in route order; for each one

* driving to it lowers every fuel level by the distance since the previous station, and
* buying ``b`` miles of fuel there turns level ``a`` into ``a + b`` for ``b * price`` plus the penalty.

"Cheapest way to arrive with ``a`` miles and leave with ``a'``" is a running minimum over ``a``,
so each station is a handful of vectorised numpy operations, whatever the tank size.

With ``stop_penalty == 0`` the result is the plain minimum fuel cost, which equals the textbook
"buy just enough to reach a cheaper station, otherwise fill up" greedy (the tests check both against
a brute-force solver).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

EPSILON = 1e-9


@dataclass(frozen=True, slots=True)
class Candidate:
    """A station that can be used, projected onto the route."""

    station: int  # opaque reference handed back to the caller (index into the station index)
    position_miles: float  # distance along the route from the start
    price: float  # USD per gallon
    offset_miles: float = 0.0  # how far the station is from the route line


@dataclass(frozen=True, slots=True)
class Purchase:
    candidate: Candidate
    arrival_miles: float  # driving range left in the tank when arriving
    buy_miles: float  # driving range bought here


class UnreachableDestination(Exception):
    """Some stretch of the route has no usable station within a tank's range."""

    def __init__(self, gap_start_miles: float, gap_end_miles: float, range_miles: float):
        super().__init__(
            f"no station between mile {gap_start_miles:.0f} and mile {gap_end_miles:.0f} "
            f"({gap_end_miles - gap_start_miles:.0f} miles, range is {range_miles:.0f})"
        )
        self.gap_start_miles = gap_start_miles
        self.gap_end_miles = gap_end_miles
        self.range_miles = range_miles


def find_range_gap(
    positions: Sequence[float], total_miles: float, range_miles: float, start_range_miles: float
) -> tuple[float, float] | None:
    """Return the first ``(from_mile, to_mile)`` stretch longer than the range allows, or ``None``."""
    previous, limit = 0.0, start_range_miles
    for position in (*positions, total_miles):
        if position - previous > limit + EPSILON:
            return previous, position
        previous, limit = position, range_miles
    return None


def _drive(levels: np.ndarray, miles: int) -> np.ndarray:
    """Fuel levels after driving ``miles`` (levels that would run dry become unreachable)."""
    driven = np.full_like(levels, np.inf)
    if miles < len(levels):
        driven[: len(levels) - miles] = levels[miles:]
    return driven


def plan_fuel_stops(
    candidates: Sequence[Candidate],
    total_miles: float,
    range_miles: float,
    mpg: float = 1.0,
    stop_penalty: float = 0.0,
    start_range_miles: float | None = None,
) -> list[Purchase]:
    """Return the purchases (in route order) of the cheapest plan.

    ``mpg`` converts a price per gallon into a price per mile; ``stop_penalty`` is the cost of making a
    stop, in the same currency as the prices. ``start_range_miles`` is the range the vehicle leaves with
    (default: a full tank). An empty list means the starting tank is enough. Distances are handled in
    whole miles. Raises :class:`UnreachableDestination` when a stretch of the route is longer than the
    range without any candidate station.
    """
    start_range = range_miles if start_range_miles is None else min(start_range_miles, range_miles)
    if total_miles <= start_range + EPSILON:
        return []

    stations = sorted(
        (c for c in candidates if 0.0 <= c.position_miles < total_miles),
        key=lambda c: (c.position_miles, c.price),
    )
    tank, trip, leaving = round(range_miles), round(total_miles), round(start_range)
    positions = [min(round(c.position_miles), trip) for c in stations]
    gap = find_range_gap(positions, trip, tank, leaving)
    if gap is not None:
        raise UnreachableDestination(float(gap[0]), float(gap[1]), float(tank))

    levels = np.arange(tank + 1, dtype=np.float64)
    all_levels = np.arange(tank + 1)
    cost = np.full(tank + 1, np.inf)  # cost[a]: cheapest way to be at this point with `a` miles of fuel
    cost[leaving] = 0.0
    sources: list[np.ndarray] = []  # per station: the arrival level that leads to each departure level
    previous = 0

    for station, position in zip(stations, positions, strict=True):
        arrived = _drive(cost, position - previous)
        per_mile = station.price / mpg

        base = arrived - per_mile * levels  # arrive with a, buy up to a' > a: base[a] + per_mile * a' + penalty
        running = np.minimum.accumulate(base)
        cheapest_arrival = np.maximum.accumulate(np.where(base <= running, all_levels, -1))

        bought = np.full(tank + 1, np.inf)
        bought[1:] = running[:-1] + per_mile * levels[1:] + stop_penalty
        buy_here = bought < arrived  # ties favour not stopping

        source = all_levels.copy()
        source[1:] = np.where(buy_here[1:], cheapest_arrival[:-1], source[1:])
        sources.append(source.astype(np.int32))
        cost = np.where(buy_here, bought, arrived)
        previous = position

    final = _drive(cost, trip - previous)
    if not np.isfinite(final.min()):  # cannot happen once the gap check passed; kept as a guard
        raise UnreachableDestination(float(previous), float(trip), float(tank))

    purchases: list[Purchase] = []
    level_after = int(final.argmin()) + (trip - previous)  # fuel in the tank after the last decision
    for i in range(len(stations) - 1, -1, -1):
        level_before = int(sources[i][level_after])
        if level_before != level_after:
            purchases.append(Purchase(stations[i], float(level_before), float(level_after - level_before)))
        level_after = level_before + positions[i] - (positions[i - 1] if i else 0)
    purchases.reverse()
    return purchases
