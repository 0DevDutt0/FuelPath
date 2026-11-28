"""Turns a :class:`~planner.services.trip.TripPlan` into the JSON the API returns."""

from __future__ import annotations

from decimal import Decimal

import numpy as np

from .services.geocoding import Location
from .services.trip import PlannedStop, TripPlan

MILLI = Decimal("0.001")


def _location(location: Location) -> dict:
    return {
        "query": location.query,
        "label": location.label,
        "lat": round(location.lat, 5),
        "lng": round(location.lng, 5),
        "resolved_by": location.source,
    }


def _stop(stop: PlannedStop) -> dict:
    station = stop.station
    return {
        "stop": stop.number,
        "station": {
            "id": station.opis_id,
            "name": station.name,
            "address": station.address,
            "city": station.city,
            "state": station.state,
        },
        "location": {"lat": round(station.lat, 5), "lng": round(station.lng, 5), "accuracy": "city-level"},
        "price_per_gallon": float(station.price),
        "mile_marker": round(stop.mile_marker, 1),
        "miles_from_previous_stop": round(stop.miles_from_previous, 1),
        "distance_from_route_miles": round(stop.offset_miles, 1),
        "fuel_on_arrival_gallons": round(stop.arrival_gallons, 2),
        "gallons_purchased": float(stop.gallons),
        "cost_usd": float(stop.cost),
    }


def _feature(kind: str, lng: float, lat: float, **properties) -> dict:
    return {
        "type": "Feature",
        "properties": {"kind": kind, **properties},
        "geometry": {"type": "Point", "coordinates": [round(lng, 5), round(lat, 5)]},
    }


def _map(plan: TripPlan) -> dict:
    features = [
        {
            "type": "Feature",
            "properties": {
                "kind": "route",
                "distance_miles": round(plan.distance_miles, 1),
                "duration_hours": round(plan.route.duration_hours, 2),
            },
            "geometry": {"type": "LineString", "coordinates": np.round(plan.line_lng_lat, 5).tolist()},
        },
        _feature("start", plan.start.lng, plan.start.lat, label=plan.start.label),
        _feature("finish", plan.finish.lng, plan.finish.lat, label=plan.finish.label),
    ]
    for stop in plan.stops:
        features.append(
            _feature(
                "fuel_stop",
                stop.station.lng,
                stop.station.lat,
                stop=stop.number,
                name=stop.station.name,
                city=stop.station.city,
                state=stop.station.state,
                price_per_gallon=float(stop.station.price),
                gallons_purchased=float(stop.gallons),
                cost_usd=float(stop.cost),
                mile_marker=round(stop.mile_marker, 1),
            )
        )
    return {"type": "FeatureCollection", "features": features}


def _assumptions(plan: TripPlan) -> list[str]:
    tank = plan.range_miles / plan.mpg
    if plan.stop_penalty_usd:
        how_stops_are_chosen = (
            f"Stops are chosen to minimise the fuel cost plus ${plan.stop_penalty_usd:g} per stop (driver time and "
            "detour), so the plan does not stop every few miles to save a few cents. That amount only steers the "
            "choice of stops; it is not part of the fuel cost reported."
        )
    else:
        how_stops_are_chosen = "Stops are chosen to minimise the fuel cost alone (no cost is put on making a stop)."
    return [
        f"The vehicle leaves with a full tank: {plan.range_miles:g} miles of range at {plan.mpg:g} mpg "
        f"({tank:g} gallons).",
        f"The fuel in the starting tank is priced at ${plan.starting_tank_price}/gal, the median price of the "
        "stations closest to the start; every other gallon is priced at the station where it is bought.",
        how_stops_are_chosen,
        f"The price file has no coordinates, so each truck stop sits at the centre of its city. Stations within "
        f"{plan.corridor_miles:g} miles of the route are considered (the band only widens when it must).",
        "A truck stop listed several times in the price file is used once, at its lowest listed price.",
    ]


def build_payload(plan: TripPlan, *, map_url: str) -> dict:
    average = (plan.total_cost / plan.trip_gallons).quantize(MILLI) if plan.trip_gallons else Decimal("0")
    return {
        "start": _location(plan.start),
        "finish": _location(plan.finish),
        "route": {
            "distance_miles": round(plan.distance_miles, 1),
            "duration_hours": round(plan.route.duration_hours, 2),
            "provider": plan.route.provider,
        },
        "total_fuel_cost_usd": float(plan.total_cost),
        "fuel": {
            "vehicle": {
                "range_miles": plan.range_miles,
                "mpg": plan.mpg,
                "tank_gallons": plan.range_miles / plan.mpg,
            },
            "trip_gallons": float(plan.trip_gallons),
            "average_price_per_gallon": float(average),
            "starting_tank": {
                "gallons_used": float(plan.starting_tank_gallons),
                "price_per_gallon": float(plan.starting_tank_price),
                "cost_usd": float(plan.starting_tank_cost),
            },
            "purchased_at_stops": {
                "stops": len(plan.stops),
                "gallons": float(plan.purchased_gallons),
                "cost_usd": float(plan.purchased_cost),
            },
        },
        "fuel_stops": [_stop(stop) for stop in plan.stops],
        "map": _map(plan),
        "map_url": map_url,
        "assumptions": _assumptions(plan),
        "meta": {
            "external_api_calls": plan.calls.as_dict(),
            "stations_considered": plan.stations_considered,
            "corridor_miles": plan.corridor_miles,
            "stop_penalty_usd": plan.stop_penalty_usd,
            "timings_ms": plan.timings_ms,
        },
    }
