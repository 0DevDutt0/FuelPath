"""End-to-end tests of the HTTP API. Only the network is faked (routing and geocoding servers)."""

import itertools
import json
from unittest import mock

import requests
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.throttling import AnonRateThrottle

from planner.services.stations import reset_station_index

from .helpers import FakeResponse, FakeSession, lng_at, osrm_body, stations_on_route, straight_route


@override_settings(ROUTING_BASE_URLS=["https://osrm.test"], NOMINATIM_MIN_INTERVAL_SECONDS=0)
class ApiTestCase(TestCase):
    lng0 = -100.0  # the synthetic routes run due east along the 40th parallel from here

    def setUp(self):
        cache.clear()
        self.session = None

    @property
    def start(self) -> str:
        return f"40.0,{self.lng0}"

    def finish_after(self, miles: float) -> str:
        return f"40.0,{lng_at(miles, 40.0, self.lng0):.5f}"

    def serve_route(self, miles: float, handler=None) -> FakeSession:
        """Fake routing server answering with a straight west-to-east route of ``miles`` miles."""
        points = straight_route(start=(40.0, self.lng0), miles_east=miles, step_miles=0.5)
        body = osrm_body(points, miles)
        self.session = FakeSession(handler or (lambda url, params: FakeResponse(body)))
        self.patch("planner.services.routing.get_session", return_value=self.session)
        return self.session

    def use_stations(self, *mile_price_pairs, offset_lat: float = 0.005):
        index = stations_on_route(*mile_price_pairs, offset_lat=offset_lat, lng0=self.lng0)
        self.patch("planner.services.trip.get_station_index", return_value=index)
        return index

    def patch(self, target, **kwargs):
        patcher = mock.patch(target, **kwargs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def plan(self, start=None, finish=None, miles=1000.0, **extra):
        query = {"start": start or self.start, "finish": finish or self.finish_after(miles), **extra}
        return self.client.get("/api/route/", query)


class PlanningTests(ApiTestCase):
    """1,000 miles, 500-mile tank. Hand-worked optimum: 40 gal at the $3.20 stop (mile 480) and 10 gal at the
    $3.10 stop (mile 900); the $3.50 stop at mile 300 and the $3.90 stop at mile 700 are never worth using."""

    def setUp(self):
        super().setUp()
        self.serve_route(1000.0)
        self.use_stations((300, 3.50), (480, 3.20), (700, 3.90), (900, 3.10))

    def test_returns_the_cheapest_stops_and_the_total_cost(self):
        response = self.plan()

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertAlmostEqual(data["route"]["distance_miles"], 1000.0, places=1)
        self.assertAlmostEqual(data["route"]["duration_hours"], 1000 / 60, places=1)

        stops = data["fuel_stops"]
        self.assertEqual([s["station"]["name"] for s in stops], ["TEST STOP 1", "TEST STOP 3"])
        self.assertEqual([s["price_per_gallon"] for s in stops], [3.2, 3.1])
        self.assertAlmostEqual(stops[0]["mile_marker"], 480, delta=1)
        self.assertAlmostEqual(stops[1]["mile_marker"], 900, delta=1)
        self.assertAlmostEqual(stops[0]["gallons_purchased"], 40, delta=0.2)
        self.assertAlmostEqual(stops[1]["gallons_purchased"], 10, delta=0.2)
        self.assertEqual([s["stop"] for s in stops], [1, 2])

    def test_the_numbers_add_up(self):
        data = self.plan().json()
        stops, fuel = data["fuel_stops"], data["fuel"]

        self.assertAlmostEqual(fuel["trip_gallons"], 100.0, places=3)  # 1000 miles at 10 mpg
        self.assertEqual(fuel["starting_tank"]["gallons_used"], 50.0)
        self.assertAlmostEqual(fuel["purchased_at_stops"]["gallons"], 50.0, places=3)  # what the tank cannot cover
        self.assertEqual(round(sum(s["gallons_purchased"] for s in stops), 3), fuel["purchased_at_stops"]["gallons"])
        self.assertEqual(round(sum(s["cost_usd"] for s in stops), 2), fuel["purchased_at_stops"]["cost_usd"])
        for stop in stops:
            self.assertAlmostEqual(stop["cost_usd"], stop["gallons_purchased"] * stop["price_per_gallon"], delta=0.006)

        # starting tank: median of the four stations (3.5, 3.2, 3.9, 3.1) = 3.35 $/gal
        self.assertAlmostEqual(fuel["starting_tank"]["price_per_gallon"], 3.35, places=3)
        self.assertAlmostEqual(fuel["starting_tank"]["cost_usd"], 167.50, places=2)
        self.assertAlmostEqual(
            data["total_fuel_cost_usd"],
            fuel["starting_tank"]["cost_usd"] + fuel["purchased_at_stops"]["cost_usd"],
            places=2,
        )
        self.assertAlmostEqual(data["total_fuel_cost_usd"], 167.5 + 40 * 3.2 + 10 * 3.1, delta=0.6)
        self.assertAlmostEqual(fuel["average_price_per_gallon"], data["total_fuel_cost_usd"] / 100, places=3)

    def test_no_leg_is_longer_than_the_vehicle_range(self):
        data = self.plan().json()
        markers = [0.0, *(s["mile_marker"] for s in data["fuel_stops"]), data["route"]["distance_miles"]]
        for before, after in itertools.pairwise(markers):
            self.assertLessEqual(after - before, 500.5)
        for stop in data["fuel_stops"]:
            self.assertGreaterEqual(stop["fuel_on_arrival_gallons"], -0.01)

    def test_one_routing_call_and_none_when_repeated(self):
        first = self.plan().json()["meta"]
        self.assertEqual(
            first["external_api_calls"],
            {"routing_api": 1, "geocoding_api": 0, "total": 1, "served_from_cache": []},
        )

        second = self.plan().json()["meta"]
        self.assertEqual(
            second["external_api_calls"],
            {"routing_api": 0, "geocoding_api": 0, "total": 0, "served_from_cache": ["route"]},
        )
        self.assertEqual(len(self.session.requests), 1)
        self.assertIn("total", first["timings_ms"])

    def test_geojson_map_is_included(self):
        data = self.plan().json()
        features = data["map"]["features"]

        self.assertEqual(data["map"]["type"], "FeatureCollection")
        self.assertEqual(
            [f["properties"]["kind"] for f in features], ["route", "start", "finish", "fuel_stop", "fuel_stop"]
        )
        line = features[0]["geometry"]
        self.assertEqual(line["type"], "LineString")
        self.assertGreater(len(line["coordinates"]), 2)
        self.assertLessEqual(len(line["coordinates"]), 3000)
        self.assertEqual(line["coordinates"][0], [-100.0, 40.0])
        self.assertAlmostEqual(line["coordinates"][-1][0], lng_at(1000), places=3)
        self.assertEqual(features[3]["properties"]["stop"], 1)
        self.assertTrue(data["map_url"].startswith("http://testserver/?"))
        self.assertIn("start=40.0%2C-100.0", data["map_url"])

    def test_format_geojson_returns_only_the_map(self):
        response = self.plan(format="geojson")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/geo+json")
        self.assertEqual(response.json()["type"], "FeatureCollection")
        self.assertEqual(len(response.json()["features"]), 5)

    def test_format_geojson_wins_over_an_accept_header_that_only_allows_json(self):
        response = self.client.get(
            "/api/route/",
            {"start": self.start, "finish": self.finish_after(1000), "format": "geojson"},
            headers={"Accept": "application/json"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/geo+json")

    def test_an_unknown_format_is_still_rejected(self):
        response = self.client.get(
            "/api/route/", {"start": self.start, "finish": self.finish_after(1000), "format": "xml"}
        )
        self.assertEqual(response.status_code, 404)

    def test_post_with_json_body_works_like_get(self):
        body = json.dumps({"start": self.start, "finish": self.finish_after(1000)})
        response = self.client.post("/api/route/", data=body, content_type="application/json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["fuel_stops"]), 2)

    def test_assumptions_are_stated(self):
        data = self.plan().json()
        assumptions = " ".join(data["assumptions"])
        for phrase in ("full tank", "median price", "city", "lowest listed price", "per stop"):
            self.assertIn(phrase, assumptions)
        self.assertEqual(data["meta"]["stop_penalty_usd"], 10.0)

    def test_the_stop_penalty_steers_the_plan_but_is_never_charged(self):
        baseline = self.plan().json()
        for penalty in (0, 500):
            cache.clear()
            with override_settings(STOP_PENALTY_USD=penalty):
                data = self.plan().json()
            self.assertEqual(data["meta"]["stop_penalty_usd"], penalty)
            self.assertEqual(len(data["fuel_stops"]), 2)  # both stops are needed for the range, whatever they cost
            # the money reported is fuel only: identical to the baseline, with nothing added for the stops
            self.assertEqual(data["total_fuel_cost_usd"], baseline["total_fuel_cost_usd"])
            self.assertEqual(data["fuel"]["purchased_at_stops"], baseline["fuel"]["purchased_at_stops"])

    def test_a_high_penalty_means_fewer_stops_and_the_same_fuel(self):
        self.serve_route(800.0)
        # prices fall steadily along the way, so the cheapest plan buys a little at every station
        self.use_stations((100, 3.30), (200, 3.28), (300, 3.26), (400, 3.24), (500, 3.22), (600, 3.20), (700, 3.18))
        results = {}
        for penalty in (0, 25):
            cache.clear()
            with override_settings(STOP_PENALTY_USD=penalty):
                results[penalty] = self.plan(miles=800.0).json()
        free, steady = results[0], results[25]

        self.assertGreaterEqual(len(free["fuel_stops"]), 3)
        self.assertEqual(len(steady["fuel_stops"]), 1)  # the single stop an 800-mile trip needs
        self.assertEqual(free["fuel"]["purchased_at_stops"]["gallons"], steady["fuel"]["purchased_at_stops"]["gallons"])
        self.assertGreaterEqual(steady["total_fuel_cost_usd"], free["total_fuel_cost_usd"])


class TripShapeTests(ApiTestCase):
    def test_trip_within_one_tank_needs_no_stop(self):
        self.serve_route(300.0)
        self.use_stations((100, 3.5), (200, 3.1))

        data = self.plan(miles=300.0).json()

        self.assertEqual(data["fuel_stops"], [])
        self.assertEqual(data["fuel"]["purchased_at_stops"], {"stops": 0, "gallons": 0.0, "cost_usd": 0.0})
        self.assertEqual(data["fuel"]["trip_gallons"], 30.0)
        self.assertAlmostEqual(data["total_fuel_cost_usd"], 30 * 3.3, places=2)  # all from the starting tank
        self.assertEqual([f["properties"]["kind"] for f in data["map"]["features"]], ["route", "start", "finish"])

    def test_a_longer_trip_needs_more_stops(self):
        self.lng0 = -110.0  # 2,000 miles east of here is still in the USA
        self.serve_route(2000.0)
        self.use_stations(*((m, 3.0 + (m % 7) / 100) for m in range(100, 2000, 100)))

        data = self.plan(miles=2000.0).json()

        self.assertGreaterEqual(len(data["fuel_stops"]), 3)  # ceil((2000 - 500) / 500)
        self.assertAlmostEqual(data["fuel"]["purchased_at_stops"]["gallons"], 150.0, places=2)
        markers = [s["mile_marker"] for s in data["fuel_stops"]]
        self.assertEqual(markers, sorted(markers))

    def test_the_corridor_widens_only_when_it_must(self):
        self.serve_route(1000.0)
        # both stations are 20 miles off the route: outside the 10-mile band, inside the 25-mile one
        self.use_stations((400, 3.30), (850, 3.40), offset_lat=20 / 69.09)

        data = self.plan().json()

        self.assertEqual(data["meta"]["corridor_miles"], 25)
        self.assertEqual(len(data["fuel_stops"]), 2)
        for stop in data["fuel_stops"]:
            self.assertAlmostEqual(stop["distance_from_route_miles"], 20, delta=0.7)

        self.use_stations((400, 3.30), (850, 3.40), offset_lat=0.0)  # on the route: the narrow band is enough
        self.assertEqual(self.plan().json()["meta"]["corridor_miles"], 10)


class ErrorTests(ApiTestCase):
    def error(self, response, status, code):
        self.assertEqual(response.status_code, status, response.content)
        body = response.json()
        self.assertEqual(set(body), {"error"})
        self.assertEqual(body["error"]["code"], code)
        self.assertTrue(body["error"]["message"])
        return body["error"]

    def test_missing_parameters(self):
        error = self.error(self.client.get("/api/route/"), 400, "invalid_request")
        self.assertEqual(set(error["details"]["fields"]), {"start", "finish"})
        self.error(self.client.get("/api/route/", {"start": "Dallas, TX"}), 400, "invalid_request")
        self.error(self.client.get("/api/route/", {"start": "   ", "finish": "Dallas, TX"}), 400, "invalid_request")

    def test_unsupported_method(self):
        self.error(self.client.put("/api/route/"), 405, "method_not_allowed")

    def test_unknown_place(self):
        self.patch("planner.services.geocoding.get_session", return_value=FakeSession(lambda u, p: FakeResponse([])))
        self.error(self.plan(start="Atlantis", finish="Dallas, TX"), 422, "location_not_found")

    def test_coordinates_outside_the_usa(self):
        self.error(self.plan(start="51.5,-0.12", finish="Dallas, TX"), 422, "outside_united_states")

    def test_same_start_and_finish_does_not_call_the_router(self):
        self.serve_route(100.0)
        self.error(self.plan(start=self.start, finish=self.start), 422, "same_location")
        self.assertEqual(self.session.requests, [])

    def test_routing_service_down(self):
        self.serve_route(100.0, handler=lambda url, params: requests.ConnectionError("down"))
        self.use_stations((50, 3.0))
        self.error(self.plan(miles=100.0), 502, "routing_unavailable")

    def test_no_drivable_route(self):
        self.serve_route(100.0, handler=lambda url, params: FakeResponse({"code": "NoRoute"}, 400))
        self.use_stations((50, 3.0))
        self.error(self.plan(miles=100.0), 422, "no_route")

    def test_a_stretch_longer_than_the_range_with_no_station(self):
        self.serve_route(1000.0)
        self.use_stations((100, 3.0))  # nothing between mile 100 and the end, 900 miles away

        error = self.error(self.plan(), 422, "fuel_gap_too_large")

        self.assertAlmostEqual(error["details"]["gap_start_mile"], 100.0, delta=1.0)  # the station's position
        self.assertAlmostEqual(error["details"]["gap_end_mile"], 1000.0, delta=0.1)  # the destination
        self.assertEqual(error["details"]["range_miles"], 500)
        self.assertIn("range", error["message"])
        self.assertIn("and mile 1,000:", error["message"])  # thousands separators, like every other mile on the page

    def test_no_station_data_loaded(self):
        from planner.errors import StationDataMissing

        self.serve_route(1000.0)
        self.patch("planner.services.trip.get_station_index", side_effect=StationDataMissing("No fuel stations"))
        self.error(self.plan(), 503, "station_data_missing")

    def test_rate_limiting_uses_the_same_error_shape(self):
        self.serve_route(100.0)
        self.use_stations((50, 3.0))
        with mock.patch.object(AnonRateThrottle, "THROTTLE_RATES", {"anon": "2/min"}):
            self.assertEqual(self.plan(miles=100.0).status_code, 200)
            self.assertEqual(self.plan(miles=100.0).status_code, 200)
            blocked = self.plan(miles=100.0)
        self.error(blocked, 429, "rate_limited")
        self.assertIn("Retry-After", blocked)


class PagesTests(ApiTestCase):
    def test_health_reports_the_station_count(self):
        index = self.use_stations((10, 3.0), (20, 3.1))
        self.patch("planner.views.get_station_index", return_value=index)
        self.assertEqual(self.client.get("/api/health/").json(), {"status": "ok", "stations": 2})

    def test_map_page(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "FuelPath")


@override_settings(ROUTING_BASE_URLS=["https://osrm.test"])
class RealStationDataTests(ApiTestCase):
    """The same request against the 6,600 real stations bundled with the project."""

    def setUp(self):
        super().setUp()
        reset_station_index()
        self.addCleanup(reset_station_index)

    def test_a_1000_mile_drive_along_the_40th_parallel(self):
        self.serve_route(1000.0)

        response = self.plan()

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertGreaterEqual(len(data["fuel_stops"]), 1)
        self.assertGreater(data["meta"]["stations_considered"], 20)
        markers = [0.0, *(s["mile_marker"] for s in data["fuel_stops"]), data["route"]["distance_miles"]]
        for before, after in itertools.pairwise(markers):
            self.assertLessEqual(after - before, 500.5)
        self.assertAlmostEqual(data["fuel"]["purchased_at_stops"]["gallons"], 50.0, places=3)
        for stop in data["fuel_stops"]:
            self.assertTrue(2.0 < stop["price_per_gallon"] < 8.0)
            self.assertLessEqual(stop["distance_from_route_miles"], data["meta"]["corridor_miles"])
            self.assertTrue(37 < stop["location"]["lat"] < 43)
