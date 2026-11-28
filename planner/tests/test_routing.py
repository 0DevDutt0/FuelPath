from unittest import mock

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from planner.errors import NoRouteFound, RoutingUnavailable
from planner.services.calls import CallLog
from planner.services.geocoding import Location
from planner.services.routing import fetch_route

from .helpers import FakeResponse, FakeSession, osrm_body, straight_route

START = Location("a", "A", 40.0, -100.0, "coordinates")
FINISH = Location("b", "B", 40.0, -81.0, "coordinates")
ROUTE = straight_route(miles_east=100.0, step_miles=5.0)


@override_settings(ROUTING_BASE_URLS=["https://osrm-a.test", "https://osrm-b.test/routed-car"])
class FetchRouteTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.calls = CallLog()

    def fetch(self, handler, *, start=START, calls=None):
        session = FakeSession(handler)
        with mock.patch("planner.services.routing.get_session", return_value=session):
            return fetch_route(start, FINISH, calls or self.calls), session

    def test_one_request_returns_distance_time_and_geometry(self):
        path, session = self.fetch(lambda url, params: FakeResponse(osrm_body(ROUTE, 250.0)))

        self.assertAlmostEqual(path.distance_miles, 250.0, places=6)
        self.assertAlmostEqual(path.duration_hours, 250.0 / 60, places=6)
        self.assertEqual(path.provider, "osrm-a.test")
        self.assertEqual(self.calls.osrm, 1)
        url, params = session.requests[0]
        self.assertEqual(url, "https://osrm-a.test/route/v1/driving/-100.000000,40.000000;-81.000000,40.000000")
        self.assertEqual(
            params, {"overview": "full", "geometries": "polyline6", "steps": "false", "alternatives": "false"}
        )

    def test_a_repeated_route_is_served_from_the_cache_without_any_request(self):
        handler = lambda url, params: FakeResponse(osrm_body(ROUTE, 250.0))  # noqa: E731
        first, _ = self.fetch(handler)
        calls = CallLog()
        # an input that differs by a metre or so is the same route
        nearby = Location("a", "A", 40.000001, -100.000001, "coordinates")
        again, session = self.fetch(lambda url, params: AssertionError("must not be called"), start=nearby, calls=calls)

        self.assertEqual(again, first)
        self.assertEqual((calls.osrm, calls.cache_hits, session.requests), (0, ["route"], []))

    def test_falls_back_to_the_second_server_when_the_first_fails(self):
        def handler(url, params):
            if "osrm-a" in url:
                return requests.Timeout("slow")
            return FakeResponse(osrm_body(ROUTE, 250.0))

        path, _ = self.fetch(handler)
        self.assertEqual(path.provider, "osrm-b.test")
        self.assertEqual(self.calls.osrm, 2)  # both attempts are counted, honestly

    def test_falls_back_on_server_errors_and_unusable_answers(self):
        for first_answer in (
            FakeResponse({"code": "Ok", "routes": []}),
            FakeResponse(None, 502),
            FakeResponse({"x": 1}),
        ):
            cache.clear()
            handler = lambda url, params, a=first_answer: (  # noqa: E731
                a if "osrm-a" in url else FakeResponse(osrm_body(ROUTE, 10.0))
            )
            path, _ = self.fetch(handler, calls=CallLog())
            self.assertEqual(path.provider, "osrm-b.test")

    def test_no_route_is_reported_without_asking_another_server(self):
        session = FakeSession(lambda url, params: FakeResponse({"code": "NoRoute", "message": "x"}, 400))
        with mock.patch("planner.services.routing.get_session", return_value=session), self.assertRaises(NoRouteFound):
            fetch_route(START, FINISH, self.calls)
        self.assertEqual(len(session.requests), 1)

    def test_a_point_far_from_any_road(self):
        session = FakeSession(lambda url, params: FakeResponse({"code": "NoSegment"}, 400))
        with (
            mock.patch("planner.services.routing.get_session", return_value=session),
            self.assertRaises(NoRouteFound) as raised,
        ):
            fetch_route(START, FINISH, self.calls)
        self.assertIn("road", raised.exception.message)

    def test_every_server_failing_is_a_clear_error(self):
        with self.assertRaises(RoutingUnavailable) as raised:
            self.fetch(lambda url, params: requests.ConnectionError("down"))
        self.assertIn("osrm-b.test", raised.exception.message)
        self.assertEqual(self.calls.osrm, 2)
