"""Road routing through an OSRM-compatible HTTP API (free, no API key).

One request per route returns the road distance, the driving time and the full geometry, so a
fresh route costs a single call; repeated routes are served from the cache and cost none. The
configured servers are tried in order, so a second call only happens when the first one fails.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.core.cache import cache

from planner.errors import NoRouteFound, RoutingUnavailable

from .calls import CallLog
from .geo import METERS_PER_MILE
from .geocoding import Location
from .http import get_session

logger = logging.getLogger(__name__)

POLYLINE_PRECISION = 6


@dataclass(frozen=True)
class RoutePath:
    distance_miles: float
    duration_hours: float
    polyline: str  # encoded with POLYLINE_PRECISION decimals
    provider: str


def fetch_route(start: Location, finish: Location, calls: CallLog) -> RoutePath:
    key = f"route:{start.lat:.4f},{start.lng:.4f}:{finish.lat:.4f},{finish.lng:.4f}"
    cached = cache.get(key)
    if cached:
        calls.cache_hits.append("route")
        return RoutePath(**cached)
    path = _request_route(start, finish, calls)
    cache.set(key, asdict(path), settings.ROUTE_CACHE_SECONDS)
    return path


def _request_route(start: Location, finish: Location, calls: CallLog) -> RoutePath:
    coordinates = f"{start.lng:.6f},{start.lat:.6f};{finish.lng:.6f},{finish.lat:.6f}"
    params = {
        "overview": "full",
        "geometries": f"polyline{POLYLINE_PRECISION}",
        "steps": "false",
        "alternatives": "false",
    }
    last_problem = "no routing server configured"

    for base_url in settings.ROUTING_BASE_URLS:
        calls.osrm += 1
        try:
            response = get_session().get(
                f"{base_url.rstrip('/')}/route/v1/driving/{coordinates}",
                params=params,
                timeout=settings.ROUTING_TIMEOUT,
            )
        except requests.RequestException as error:
            last_problem = f"{urlsplit(base_url).netloc}: {error.__class__.__name__}"
            logger.warning("Routing request failed (%s)", last_problem)
            continue

        try:
            body = response.json()
        except ValueError:
            body = {}
        code = body.get("code")

        if code in {"NoRoute", "NoSegment"}:
            raise NoRouteFound(
                "No driving route exists between these two locations."
                if code == "NoRoute"
                else "One of the locations is too far from a drivable road."
            )
        if response.status_code == 200 and code == "Ok" and body.get("routes"):
            route = body["routes"][0]
            return RoutePath(
                distance_miles=route["distance"] / METERS_PER_MILE,
                duration_hours=route["duration"] / 3600.0,
                polyline=route["geometry"],
                provider=urlsplit(base_url).netloc,
            )
        last_problem = f"{urlsplit(base_url).netloc}: HTTP {response.status_code} {code or ''}".strip()
        logger.warning("Routing request rejected (%s)", last_problem)

    raise RoutingUnavailable(f"The routing service is not available right now ({last_problem}).")
