"""Turning the user's start/finish text into coordinates.

Resolution order, cheapest first:

1. ``"lat,lng"`` coordinates                      -> no lookup at all
2. ``"City, ST"`` / ``"City, State"``             -> offline Census gazetteer, no network call
3. anything else (street addresses, landmarks...) -> one Nominatim request (cached afterwards)
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass
from typing import NoReturn

import requests
from django.conf import settings
from django.core.cache import cache

from planner.errors import GeocodingUnavailable, LocationNotFound, OutsideUnitedStates

from .calls import CallLog
from .geo import in_united_states
from .http import get_session
from .places import get_place_index, split_city_state

logger = logging.getLogger(__name__)

_COORDINATES = re.compile(r"^\s*([-+]?\d{1,3}(?:\.\d+)?)\s*[,;\s]\s*([-+]?\d{1,3}(?:\.\d+)?)\s*$")


@dataclass(frozen=True)
class Location:
    query: str  # what the caller typed
    label: str  # a readable name
    lat: float
    lng: float
    source: str  # coordinates | gazetteer | nominatim


def resolve_location(text: str, calls: CallLog) -> Location:
    query = " ".join(str(text).split())
    if not query:
        raise LocationNotFound("A location must not be empty.")

    match = _COORDINATES.match(query)
    if match:
        lat, lng = float(match.group(1)), float(match.group(2))
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise LocationNotFound(f"'{query}' is not a valid latitude/longitude pair.")
        if not in_united_states(lat, lng):
            raise OutsideUnitedStates(f"The coordinates '{query}' are not in the United States.")
        return Location(query, f"{lat:.5f}, {lng:.5f}", lat, lng, "coordinates")

    parsed = split_city_state(query)
    if parsed:
        city, state = parsed
        place = get_place_index().lookup(city, state)
        if place:
            return Location(query, f"{city}, {state}", place.lat, place.lng, "gazetteer")

    return nominatim_search(query, calls)


_rate_lock = threading.Lock()
_last_request_at = 0.0
_MISSES = {"not_found": LocationNotFound, "outside": OutsideUnitedStates}


def _remember_miss(cache_key: str, kind: str, message: str) -> NoReturn:
    """Cache a lookup that found nothing usable for a few minutes, then raise the matching error."""
    cache.set(cache_key, {"miss": kind, "message": message}, settings.GEOCODE_MISS_CACHE_SECONDS)
    raise _MISSES[kind](message)


def nominatim_search(query: str, calls: CallLog) -> Location:
    """Geocode free text in the USA with Nominatim (cached; at most one request per second)."""
    global _last_request_at
    cache_key = "geocode:" + hashlib.sha1(query.casefold().encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached:
        calls.cache_hits.append("geocoding")
        if "miss" in cached:  # a recent lookup found nothing usable: do not ask the free service again
            raise _MISSES[cached["miss"]](cached["message"])
        return Location(**cached)

    params = {"q": query, "format": "jsonv2", "countrycodes": "us", "limit": 1, "addressdetails": 0}
    with _rate_lock:  # Nominatim's usage policy: an absolute maximum of one request per second
        wait = settings.NOMINATIM_MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        calls.nominatim += 1
        try:
            response = get_session().get(settings.NOMINATIM_URL, params=params, timeout=settings.GEOCODE_TIMEOUT)
            response.raise_for_status()
            results = response.json()
        except (requests.RequestException, ValueError) as error:
            logger.warning("Nominatim lookup failed for %r: %s", query, error)
            raise GeocodingUnavailable("The geocoding service is not responding; try 'City, ST' or lat,lng.") from error
        finally:
            _last_request_at = time.monotonic()

    if not results:
        _remember_miss(cache_key, "not_found", f"Could not find a location in the United States for '{query}'.")
    top = results[0]
    lat, lng = float(top["lat"]), float(top["lon"])
    if not in_united_states(lat, lng):
        _remember_miss(cache_key, "outside", f"'{query}' resolved to a place outside the United States.")
    location = Location(query, str(top.get("display_name") or query), lat, lng, "nominatim")
    cache.set(cache_key, asdict(location), settings.GEOCODE_CACHE_SECONDS)
    return location
