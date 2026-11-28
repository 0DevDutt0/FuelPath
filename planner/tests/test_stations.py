import random

import numpy as np
from django.test import SimpleTestCase, TestCase

from planner.errors import StationDataMissing
from planner.models import FuelStation
from planner.services.geo import MILES_PER_DEGREE_LAT, RouteGeometry, haversine_miles
from planner.services.stations import StationIndex

from .helpers import lng_at, make_index, stations_on_route, straight_route


def sample_of(miles_east=1000.0, step=0.5):
    route = np.array(straight_route(miles_east=miles_east, step_miles=step))
    return RouteGeometry.from_points(route).sample(1.0)


class CorridorTests(SimpleTestCase):
    def test_position_and_offset_of_nearby_stations(self):
        index = make_index(
            [
                (40.0 + 2 / MILES_PER_DEGREE_LAT, lng_at(300), 3.5),  # 2 miles north of mile 300
                (40.0, lng_at(640), 3.2),  # on the route at mile 640
                (40.0 - 30 / MILES_PER_DEGREE_LAT, lng_at(500), 3.0),  # 30 miles south: outside a 25-mile band
                (45.0, lng_at(500, 45.0), 2.0),  # far away
            ]
        )
        corridor = index.corridor(sample_of(), max_offset_miles=25)
        order = np.argsort(corridor.position_miles)
        self.assertEqual(list(corridor.station_ids[order]), [0, 1])
        np.testing.assert_allclose(corridor.position_miles[order], [300, 640], atol=1.0)
        np.testing.assert_allclose(corridor.offset_miles[order], [2.0, 0.0], atol=0.6)
        self.assertEqual(len(corridor.candidates(max_offset_miles=1.0)), 1)  # only the on-route one fits a 1-mile band
        self.assertEqual(len(index.corridor(sample_of(), max_offset_miles=35).station_ids), 3)

    def test_matches_a_brute_force_search_on_a_curved_route(self):
        rnd = random.Random(5)
        lat, lng, points = 36.0, -110.0, []
        for _ in range(3000):  # a meandering route, roughly 1,000+ miles
            lat += rnd.uniform(-0.03, 0.04)
            lng += rnd.uniform(0.0, 0.06)
            points.append((lat, lng))
        geometry = RouteGeometry.from_points(np.array(points))
        sample = geometry.sample(1.0)
        index = make_index((rnd.uniform(33, 44), rnd.uniform(-112, -80), 3.0 + rnd.random()) for _ in range(1500))
        band = 40.0

        corridor = index.corridor(sample, band)

        distances = np.asarray(
            haversine_miles(index.lat[:, None], index.lng[:, None], sample.lat[None, :], sample.lng[None, :])
        )
        expected_offset = distances.min(axis=1)
        expected_ids = np.flatnonzero(expected_offset <= band)
        # the search uses a fast flat-earth approximation, so allow stations right at the edge to differ
        sure_inside = set(np.flatnonzero(expected_offset <= band - 0.5))
        sure_outside = set(np.flatnonzero(expected_offset > band + 0.5))
        found = set(corridor.station_ids.tolist())
        self.assertTrue(sure_inside <= found)
        self.assertFalse(found & sure_outside)
        self.assertGreater(len(expected_ids), 50)
        order = np.argsort(corridor.station_ids)
        ids = corridor.station_ids[order]
        np.testing.assert_allclose(corridor.offset_miles[order], expected_offset[ids], atol=0.5)
        np.testing.assert_allclose(
            corridor.position_miles[order], sample.miles[distances[ids].argmin(axis=1)], atol=2.0
        )

    def test_empty_corridor(self):
        index = make_index([(10.0, 10.0, 3.0)])
        corridor = index.corridor(sample_of(), 25)
        self.assertEqual(len(corridor.station_ids), 0)
        self.assertEqual(corridor.candidates(25), [])

    def test_price_around_a_point_is_a_median(self):
        index = stations_on_route((0, 3.0), (10, 5.0), (20, 4.0), (30, 9.0), (4000, 1.0))
        self.assertEqual(index.median_price_near(40.0, lng_at(0), 3), 4.0)  # the three nearest: 3, 5, 4
        self.assertEqual(index.median_price_near(40.0, lng_at(0), 99), 4.0)  # fewer stations than asked for


class StationDataTests(TestCase):
    def test_index_is_empty_without_stations(self):
        FuelStation.objects.all().delete()
        with self.assertRaises(StationDataMissing):
            StationIndex.from_database()

    def test_bundled_data_is_loaded_by_the_migration_and_looks_sane(self):
        index = StationIndex.from_database()
        self.assertGreater(len(index), 6500)
        self.assertTrue(np.all((index.lat > 24) & (index.lat < 49.6)))
        self.assertTrue(np.all((index.lng > -125.2) & (index.lng < -66.8)))
        self.assertTrue(np.all((index.price > 2.0) & (index.price < 8.0)))
        self.assertEqual(len({r.opis_id for r in index.records}), len(index))
        self.assertFalse({r.state for r in index.records} & {"ON", "AB", "BC", "MB", "SK"})  # no Canadian provinces
