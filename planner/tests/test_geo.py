import random

import numpy as np
from django.test import SimpleTestCase

from planner.services.geo import (
    RouteGeometry,
    decode_polyline,
    haversine_miles,
    in_united_states,
)

from .helpers import encode_polyline, straight_route


class HaversineTests(SimpleTestCase):
    def test_new_york_to_los_angeles(self):
        miles = float(haversine_miles(40.7128, -74.0060, 34.0522, -118.2437))
        self.assertAlmostEqual(miles, 2445, delta=8)

    def test_one_degree_of_latitude(self):
        self.assertAlmostEqual(float(haversine_miles(0, 0, 1, 0)), 69.09, delta=0.05)

    def test_broadcasts_over_arrays(self):
        miles = haversine_miles(np.array([0.0, 0.0]), np.array([0.0, 0.0]), np.array([1.0, 2.0]), np.array([0.0, 0.0]))
        self.assertEqual(miles.shape, (2,))
        self.assertAlmostEqual(miles[1] / miles[0], 2.0, places=6)


class DecodePolylineTests(SimpleTestCase):
    def test_reference_example_from_the_polyline_specification(self):
        decoded = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5)
        np.testing.assert_allclose(decoded, [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]])

    def test_round_trip_of_a_random_walk(self):
        rnd = random.Random(7)
        lat, lng, points = 37.0, -95.0, []
        for _ in range(2000):
            lat += rnd.uniform(-0.01, 0.01)
            lng += rnd.uniform(-0.01, 0.01)
            points.append((lat, lng))
        decoded = decode_polyline(encode_polyline(points, 6), precision=6)
        np.testing.assert_allclose(decoded, points, atol=1e-6)

    def test_rejects_malformed_input(self):
        for bad in ("", "not a polyline é", "_p~iF~ps|", "_p~iF"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                decode_polyline(bad, precision=5)


class RouteGeometryTests(SimpleTestCase):
    def setUp(self):
        self.points = np.array(straight_route(miles_east=200.0, step_miles=0.2))

    def test_total_distance_is_rescaled_to_the_provider_distance(self):
        geometry = RouteGeometry.from_points(self.points, total_miles=210.0)
        self.assertAlmostEqual(geometry.total_miles, 210.0, places=6)
        self.assertEqual(geometry.miles[0], 0.0)

    def test_sampling_is_roughly_one_vertex_per_mile_and_keeps_both_ends(self):
        geometry = RouteGeometry.from_points(self.points)
        sample = geometry.sample(1.0)
        self.assertAlmostEqual(len(sample.miles), 201, delta=2)
        self.assertEqual(sample.miles[0], 0.0)
        self.assertAlmostEqual(sample.miles[-1], geometry.total_miles, places=6)
        self.assertTrue(np.all(np.diff(sample.miles) > 0))
        self.assertLess(np.max(np.diff(sample.miles)), 1.3)

    def test_simplification_respects_the_point_budget_and_keeps_the_end_points(self):
        rnd = random.Random(1)
        wiggly = np.array([(lat + rnd.uniform(-0.002, 0.002), lng) for lat, lng in self.points])
        geometry = RouteGeometry.from_points(wiggly)
        simplified = geometry.simplified_lng_lat(max_points=60)
        self.assertLessEqual(len(simplified), 60)
        np.testing.assert_allclose(simplified[0], wiggly[0, ::-1])
        np.testing.assert_allclose(simplified[-1], wiggly[-1, ::-1])

    def test_short_routes_are_returned_unsimplified_in_lng_lat_order(self):
        geometry = RouteGeometry.from_points(self.points[:50])
        np.testing.assert_allclose(geometry.simplified_lng_lat(max_points=100), self.points[:50, ::-1])

    def test_needs_two_points(self):
        with self.assertRaises(ValueError):
            RouteGeometry.from_points(np.array([[40.0, -100.0]]))


class UnitedStatesBoundsTests(SimpleTestCase):
    def test_inside_and_outside(self):
        self.assertTrue(in_united_states(40.7, -74.0))  # New York
        self.assertTrue(in_united_states(61.2, -149.9))  # Anchorage
        self.assertTrue(in_united_states(21.3, -157.9))  # Honolulu
        self.assertFalse(in_united_states(51.5, -0.1))  # London
        self.assertFalse(in_united_states(19.4, -99.1))  # Mexico City
