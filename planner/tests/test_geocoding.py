from unittest import mock

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from planner.errors import GeocodingUnavailable, LocationNotFound, OutsideUnitedStates
from planner.services import geocoding
from planner.services.calls import CallLog
from planner.services.geocoding import resolve_location

from .helpers import FakeResponse, FakeSession

WHITE_HOUSE = [{"lat": "38.8977", "lon": "-77.0365", "display_name": "White House, Washington, DC, United States"}]


def no_http(url, params):
    raise AssertionError(f"unexpected HTTP request to {url}")


@override_settings(NOMINATIM_MIN_INTERVAL_SECONDS=0)
class ResolveLocationTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        geocoding._last_request_at = 0.0
        self.calls = CallLog()

    def use_session(self, handler):
        session = FakeSession(handler)
        patcher = mock.patch("planner.services.geocoding.get_session", return_value=session)
        patcher.start()
        self.addCleanup(patcher.stop)
        return session

    def test_coordinates_need_no_lookup(self):
        self.use_session(no_http)
        for text in ("40.7128,-74.0060", "40.7128, -74.0060", "40.7128 -74.0060"):
            with self.subTest(text=text):
                location = resolve_location(text, self.calls)
                self.assertEqual((location.lat, location.lng, location.source), (40.7128, -74.006, "coordinates"))
        self.assertEqual(self.calls.nominatim, 0)

    def test_invalid_or_foreign_coordinates(self):
        with self.assertRaises(LocationNotFound):
            resolve_location("95, 10", self.calls)
        with self.assertRaises(OutsideUnitedStates):
            resolve_location("51.5, -0.12", self.calls)  # London

    def test_city_and_state_use_the_offline_gazetteer(self):
        self.use_session(no_http)
        location = resolve_location("Los Angeles, CA", self.calls)
        self.assertEqual(location.source, "gazetteer")
        self.assertAlmostEqual(location.lat, 34.05, delta=0.25)
        self.assertEqual(location.label, "Los Angeles, CA")
        self.assertEqual(self.calls.nominatim, 0)

    def test_free_text_goes_to_nominatim_once_and_is_then_cached(self):
        session = self.use_session(lambda url, params: FakeResponse(WHITE_HOUSE))
        text = "1600 Pennsylvania Ave NW, Washington, DC"

        first = resolve_location(text, self.calls)

        self.assertEqual((first.source, first.lat, first.lng), ("nominatim", 38.8977, -77.0365))
        self.assertEqual(self.calls.nominatim, 1)
        _, params = session.requests[0]
        self.assertEqual((params["countrycodes"], params["limit"], params["q"]), ("us", 1, text))

        again = CallLog()
        self.assertEqual(resolve_location(text, again), first)
        self.assertEqual((again.nominatim, again.cache_hits), (0, ["geocoding"]))
        self.assertEqual(len(session.requests), 1)

    def test_unknown_place_is_remembered_so_the_service_is_not_asked_again(self):
        session = self.use_session(lambda url, params: FakeResponse([]))
        with self.assertRaises(LocationNotFound):
            resolve_location("Nowhere, ZZ", self.calls)
        self.assertEqual(self.calls.nominatim, 1)

        again = CallLog()
        with self.assertRaises(LocationNotFound):
            resolve_location("nowhere, zz", again)  # same place, different spelling of the case
        self.assertEqual((again.nominatim, again.cache_hits), (0, ["geocoding"]))
        self.assertEqual(len(session.requests), 1)

    def test_result_outside_the_usa(self):
        self.use_session(lambda url, params: FakeResponse([{"lat": "51.5", "lon": "-0.12", "display_name": "London"}]))
        with self.assertRaises(OutsideUnitedStates):
            resolve_location("London Eye", self.calls)

    def test_empty_input(self):
        with self.assertRaises(LocationNotFound):
            resolve_location("   ", self.calls)

    def test_geocoder_failures_become_a_clear_error(self):
        failures = {
            "connection error": requests.ConnectionError("down"),
            "server error": FakeResponse([], status_code=503),
            "not json": FakeResponse(None),
        }
        for name, failure in failures.items():
            with (
                self.subTest(name),
                mock.patch(
                    "planner.services.geocoding.get_session",
                    return_value=FakeSession(lambda url, params, answer=failure: answer),
                ),
                self.assertRaises(GeocodingUnavailable),
            ):
                resolve_location(f"Somewhere {name}", CallLog())

    @override_settings(NOMINATIM_MIN_INTERVAL_SECONDS=1.1)
    def test_requests_are_spaced_to_respect_the_usage_policy(self):
        self.use_session(lambda url, params: FakeResponse(WHITE_HOUSE))
        with mock.patch("planner.services.geocoding.time.sleep") as sleep:
            resolve_location("first address", self.calls)
            resolve_location("second address", self.calls)
        sleep.assert_called()
        self.assertLessEqual(sleep.call_args.args[0], 1.1)
        self.assertGreater(sleep.call_args.args[0], 0)
