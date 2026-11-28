"""One trip, end to end: locate -> route -> stations along the route -> fuel plan -> cost."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

import numpy as np
from django.conf import settings

from planner.errors import FuelGapTooLarge, SameLocation

from .calls import CallLog
from .fuel import Purchase, UnreachableDestination, plan_fuel_stops
from .geo import RouteGeometry, decode_polyline, haversine_miles
from .geocoding import Location, resolve_location
from .routing import POLYLINE_PRECISION, RoutePath, fetch_route
from .stations import Corridor, StationRecord, get_station_index

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
MILLI = Decimal("0.001")


@dataclass(frozen=True)
class PlannedStop:
    number: int
    station: StationRecord
    mile_marker: float  # distance from the start along the route
    miles_from_previous: float
    offset_miles: float  # how far the station is from the route line
    arrival_gallons: float  # fuel in the tank on arrival
    gallons: Decimal  # fuel bought here
    cost: Decimal


@dataclass(frozen=True)
class TripPlan:
    start: Location
    finish: Location
    route: RoutePath
    line_lng_lat: np.ndarray  # simplified route line, GeoJSON order
    distance_miles: float
    range_miles: float
    mpg: float
    stop_penalty_usd: float  # how much a stop was assumed to cost when comparing plans (never charged)
    stops: list[PlannedStop]
    corridor_miles: float  # the narrowest band around the route that allowed a plan
    stations_considered: int
    trip_gallons: Decimal
    starting_tank_gallons: Decimal
    starting_tank_price: Decimal
    starting_tank_cost: Decimal
    purchased_gallons: Decimal
    purchased_cost: Decimal
    total_cost: Decimal
    calls: CallLog
    timings_ms: dict[str, float]


@contextmanager
def _timed(timings: dict[str, float], name: str) -> Iterator[None]:
    began = time.perf_counter()
    try:
        yield
    finally:
        timings[name] = round((time.perf_counter() - began) * 1000, 1)


def _gallons(value: float) -> Decimal:
    return Decimal(repr(round(value, 3))).quantize(MILLI)


def _plan_with_widening(
    corridor: Corridor,
    total_miles: float,
    range_miles: float,
    mpg: float,
    stop_penalty: float,
    tiers: tuple[float, ...],
) -> tuple[list[Purchase], float, int]:
    """Plan with the narrowest corridor that works; widen only if a stretch would be longer than the range."""
    for number, tier in enumerate(tiers, start=1):
        candidates = corridor.candidates(tier)
        try:
            purchases = plan_fuel_stops(candidates, total_miles, range_miles, mpg=mpg, stop_penalty=stop_penalty)
            return purchases, tier, len(candidates)
        except UnreachableDestination as gap:
            if number == len(tiers):
                raise FuelGapTooLarge(
                    f"No fuel station within {tier:g} miles of the route between mile {gap.gap_start_miles:,.0f} and "
                    f"mile {gap.gap_end_miles:,.0f}: that stretch is "
                    f"{gap.gap_end_miles - gap.gap_start_miles:,.0f} miles long but the vehicle's range is "
                    f"{range_miles:,.0f} miles.",
                    details={
                        "gap_start_mile": round(gap.gap_start_miles, 1),
                        "gap_end_mile": round(gap.gap_end_miles, 1),
                        "range_miles": range_miles,
                        "corridor_miles": tier,
                    },
                ) from gap
    raise AssertionError("CORRIDOR_TIERS_MILES must not be empty")  # pragma: no cover


def plan_trip(start_text: str, finish_text: str) -> TripPlan:
    calls, timings = CallLog(), {}
    began = time.perf_counter()

    with _timed(timings, "geocoding"):
        start = resolve_location(start_text, calls)
        finish = resolve_location(finish_text, calls)
    if float(haversine_miles(start.lat, start.lng, finish.lat, finish.lng)) < 0.1:
        raise SameLocation("The start and finish are the same place.")

    with _timed(timings, "routing"):
        route = fetch_route(start, finish, calls)

    with _timed(timings, "planning"):
        range_miles, mpg = float(settings.VEHICLE_RANGE_MILES), float(settings.VEHICLE_MPG)
        stop_penalty = float(settings.STOP_PENALTY_USD)
        tiers = tuple(float(t) for t in settings.CORRIDOR_TIERS_MILES)

        geometry = RouteGeometry.from_points(decode_polyline(route.polyline, POLYLINE_PRECISION), route.distance_miles)
        index = get_station_index()
        corridor = index.corridor(geometry.sample(settings.ROUTE_SAMPLE_SPACING_MILES), max(tiers))
        purchases, band, considered = _plan_with_widening(
            corridor, geometry.total_miles, range_miles, mpg, stop_penalty, tiers
        )

        stops = _stops_with_costs(purchases, index.records, geometry.total_miles, range_miles, mpg)
        starting_gallons = _gallons(min(range_miles, geometry.total_miles) / mpg)
        reference_price = index.median_price_near(start.lat, start.lng, settings.STARTING_TANK_PRICE_SAMPLE)
        starting_price = Decimal(repr(round(reference_price, 3))).quantize(MILLI)
        starting_cost = (starting_gallons * starting_price).quantize(CENT, ROUND_HALF_UP)
        purchased_gallons = sum((s.gallons for s in stops), Decimal("0.000"))
        purchased_cost = sum((s.cost for s in stops), Decimal("0.00"))

        line = geometry.simplified_lng_lat(settings.ROUTE_GEOMETRY_MAX_POINTS)

    timings["total"] = round((time.perf_counter() - began) * 1000, 1)
    logger.info(
        "trip %r -> %r: %.0f mi, %d stops, calls=%s, %.0f ms",
        start_text,
        finish_text,
        geometry.total_miles,
        len(stops),
        calls.as_dict(),
        timings["total"],
    )
    return TripPlan(
        start=start,
        finish=finish,
        route=route,
        line_lng_lat=line,
        distance_miles=geometry.total_miles,
        range_miles=range_miles,
        mpg=mpg,
        stop_penalty_usd=stop_penalty,
        stops=stops,
        corridor_miles=band,
        stations_considered=considered,
        trip_gallons=starting_gallons + purchased_gallons,
        starting_tank_gallons=starting_gallons,
        starting_tank_price=starting_price,
        starting_tank_cost=starting_cost,
        purchased_gallons=purchased_gallons,
        purchased_cost=purchased_cost,
        total_cost=starting_cost + purchased_cost,
        calls=calls,
        timings_ms=timings,
    )


def _stops_with_costs(
    purchases: list[Purchase], records: list[StationRecord], total_miles: float, range_miles: float, mpg: float
) -> list[PlannedStop]:
    gallons = [_gallons(p.buy_miles / mpg) for p in purchases]
    if gallons:  # tie the per-stop rounding out so the stops add up to exactly what the trip needs
        gallons[-1] += _gallons(max(total_miles - range_miles, 0.0) / mpg) - sum(gallons, Decimal("0.000"))

    stops, previous_marker = [], 0.0
    for number, (purchase, bought) in enumerate(zip(purchases, gallons, strict=True), start=1):
        station = records[purchase.candidate.station]
        marker = purchase.candidate.position_miles
        stops.append(
            PlannedStop(
                number=number,
                station=station,
                mile_marker=marker,
                miles_from_previous=marker - previous_marker,
                offset_miles=purchase.candidate.offset_miles,
                arrival_gallons=purchase.arrival_miles / mpg,
                gallons=bought,
                cost=(bought * station.price).quantize(CENT, ROUND_HALF_UP),
            )
        )
        previous_marker = marker
    return stops
