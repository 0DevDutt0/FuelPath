"""Domain errors. Each carries the HTTP status and machine-readable code the API reports."""

from __future__ import annotations


class PlannerError(Exception):
    status_code = 400
    code = "planner_error"

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class LocationNotFound(PlannerError):
    status_code = 422
    code = "location_not_found"


class OutsideUnitedStates(PlannerError):
    status_code = 422
    code = "outside_united_states"


class SameLocation(PlannerError):
    status_code = 422
    code = "same_location"


class NoRouteFound(PlannerError):
    status_code = 422
    code = "no_route"


class FuelGapTooLarge(PlannerError):
    status_code = 422
    code = "fuel_gap_too_large"


class RoutingUnavailable(PlannerError):
    status_code = 502
    code = "routing_unavailable"


class GeocodingUnavailable(PlannerError):
    status_code = 502
    code = "geocoding_unavailable"


class StationDataMissing(PlannerError):
    status_code = 503
    code = "station_data_missing"
