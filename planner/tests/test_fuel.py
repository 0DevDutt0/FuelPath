"""Tests for the fuel-stop planner, including comparisons with independent reference solvers."""

import random

from django.test import SimpleTestCase

from planner.services.fuel import Candidate, UnreachableDestination, plan_fuel_stops

INF = float("inf")
TINY = 1e-6  # a penalty so small that it only breaks ties in favour of fewer stops


def candidates(*pairs):
    return [Candidate(station=i, position_miles=float(pos), price=float(price)) for i, (pos, price) in enumerate(pairs)]


def plan(stations, total, rng, *, mpg=1.0, penalty=0.0, start_range=None):
    return plan_fuel_stops(
        candidates(*stations), total, rng, mpg=mpg, stop_penalty=penalty, start_range_miles=start_range
    )


def fuel_cost(purchases, mpg=1.0):
    return sum(p.buy_miles / mpg * p.candidate.price for p in purchases)


# --- independent reference solvers (small integer instances, 1 mile per unit of fuel) ----------------


def brute_force_cost(stations, total, rng, start_range, penalty=0.0):
    """Textbook DP over (station, fuel on board): cheapest fuel cost + penalty per stop, or None if infeasible."""
    best = {start_range: 0.0}
    previous = 0
    for position, price in stations:
        drive = position - previous
        arrived: dict[int, float] = {}
        for fuel, cost in best.items():
            if fuel - drive >= 0:
                arrived[fuel - drive] = min(arrived.get(fuel - drive, INF), cost)
        filled: dict[int, float] = {}
        for fuel, cost in arrived.items():
            for bought in range(rng - fuel + 1):
                total_cost = cost + bought * price + (penalty if bought else 0.0)
                filled[fuel + bought] = min(filled.get(fuel + bought, INF), total_cost)
        best, previous = filled, position
    finals = [cost for fuel, cost in best.items() if fuel - (total - previous) >= 0]
    return min(finals) if finals else None


def classic_greedy(stations, total, rng, start_range):
    """'Buy just enough to reach the nearest cheaper station, otherwise fill up'. Returns (cost, stops)."""
    fuel, previous, stops, cost = start_range, 0, 0, 0
    for i, (position, price) in enumerate(stations):
        fuel -= position - previous
        previous = position
        if fuel < 0:
            return None
        cheaper = next((k for k in range(i + 1, len(stations)) if stations[k][1] < price), None)
        if cheaper is not None and stations[cheaper][0] - position <= rng:
            need = stations[cheaper][0] - position
        elif total - position <= rng:
            need = total - position
        else:
            need = rng
        buy = max(0, need - fuel)
        if buy:
            stops, cost, fuel = stops + 1, cost + buy * price, fuel + buy
    return (cost, stops) if fuel >= total - previous else None


class PlannerScenarioTests(SimpleTestCase):
    def test_hand_worked_example(self):
        # 500-mile tank, 1200-mile trip: fuel up at the 3.2 station (mile 450), then at the 3.1 one (mile 950).
        purchases = plan([(200, 3.5), (450, 3.2), (700, 3.9), (950, 3.1)], 1200, 500)
        self.assertEqual([p.candidate.station for p in purchases], [1, 3])
        self.assertEqual([p.buy_miles for p in purchases], [450, 250])
        self.assertEqual([p.arrival_miles for p in purchases], [50, 0])
        self.assertAlmostEqual(fuel_cost(purchases), 450 * 3.2 + 250 * 3.1)

    def test_trip_within_range_needs_no_stops(self):
        self.assertEqual(plan([(100, 3.0)], 500, 500), [])
        self.assertEqual(plan([], 120, 500), [])

    def test_equal_priced_run_uses_the_minimum_number_of_stops(self):
        stations = [(p, 3.0) for p in range(100, 2000, 100)]
        self.assertEqual(len(plan(stations, 2000, 500, penalty=TINY)), 3)  # ceil((2000 - 500) / 500)
        # The textbook greedy tops up at every station until the destination is within range.
        self.assertEqual(classic_greedy(stations, 2000, 500, 500)[1], 15)

    def test_buys_only_what_is_needed_to_reach_a_cheaper_station(self):
        # Station A (mile 400) is dear, B (mile 600) is cheap: only the 100 miles up to B are bought at A.
        purchases = plan([(400, 4.0), (600, 3.0)], 1000, 500)
        self.assertEqual([(p.candidate.station, p.buy_miles) for p in purchases], [(0, 100), (1, 400)])

    def test_prefers_the_cheaper_of_two_stations_at_the_same_mile(self):
        purchases = plan([(400, 3.9), (400, 3.1)], 900, 500)
        self.assertEqual([p.candidate.station for p in purchases], [1])

    def test_destination_exactly_at_the_end_of_the_range(self):
        self.assertEqual(plan([(100, 3.0)], 500, 500), [])

    def test_reports_the_stretch_that_cannot_be_fuelled(self):
        with self.assertRaises(UnreachableDestination) as raised:
            plan([(200, 3.0), (900, 3.0)], 1200, 500)
        self.assertEqual((raised.exception.gap_start_miles, raised.exception.gap_end_miles), (200, 900))

    def test_first_station_must_be_within_the_starting_range(self):
        with self.assertRaises(UnreachableDestination) as raised:
            plan([(600, 3.0)], 900, 500)
        self.assertEqual((raised.exception.gap_start_miles, raised.exception.gap_end_miles), (0, 600))

    def test_last_station_must_be_within_range_of_the_destination(self):
        with self.assertRaises(UnreachableDestination):
            plan([(400, 3.0)], 1000, 500)

    def test_stations_beyond_the_route_are_ignored(self):
        purchases = plan([(450, 3.0), (1500, 1.0), (-10, 1.0)], 800, 500)
        self.assertEqual([p.candidate.station for p in purchases], [0])

    def test_lower_starting_range(self):
        purchases = plan([(100, 3.0)], 300, 500, start_range=150)
        self.assertEqual([(p.candidate.station, p.arrival_miles, p.buy_miles) for p in purchases], [(0, 50, 150)])

    def test_fractional_positions_are_handled_in_whole_miles(self):
        purchases = plan_fuel_stops([Candidate(0, 449.6, 3.0)], 800.4, 500, mpg=10)
        self.assertEqual([(p.arrival_miles, p.buy_miles) for p in purchases], [(50.0, 300.0)])


class StopPenaltyTests(SimpleTestCase):
    def rising_prices(self):
        # a station every 20 miles; each one is a little dearer than the one before (like a price gradient)
        return [(20 * i, 3.0 + 0.002 * i) for i in range(1, 75)]

    def test_without_a_penalty_the_cheapest_plan_tops_up_at_every_station(self):
        purchases = plan(self.rising_prices(), 1500, 500, mpg=10)
        self.assertGreater(len(purchases), 20)
        self.assertLess(min(p.buy_miles for p in purchases), 30)

    def test_a_penalty_removes_the_pointless_stops(self):
        free = plan(self.rising_prices(), 1500, 500, mpg=10)
        costly = plan(self.rising_prices(), 1500, 500, mpg=10, penalty=10.0)

        self.assertEqual(len(costly), 2)  # the minimum a 500-mile tank allows for 1,500 miles
        self.assertEqual([p.candidate.position_miles for p in costly], [500, 1000])
        extra = fuel_cost(costly, 10) - fuel_cost(free, 10)
        self.assertGreater(extra, 0)  # the cheaper top-ups were given up ...
        self.assertLess(extra, 0.015 * fuel_cost(free, 10))  # ... for less than 1.5% of the fuel bill
        self.assertEqual(sum(p.buy_miles for p in costly), sum(p.buy_miles for p in free))  # same fuel either way

    def test_the_penalty_is_weighed_against_savings_in_dollars(self):
        # A (mile 500) alone can fuel the trip. Adding B (mile 250, $0.30/gal cheaper) costs one more stop and
        # moves 250 miles of fuel to the cheaper price: 25 gal at 10 mpg saves $7.50, 2.5 gal at 100 mpg only $0.75.
        stations = [(250, 3.0), (500, 3.3)]
        for mpg, penalty, stops_expected in ((10, 1.0, 2), (100, 1.0, 1), (10, 10.0, 1)):
            with self.subTest(mpg=mpg, penalty=penalty):
                purchases = plan(stations, 1000, 500, mpg=mpg, penalty=penalty)
                self.assertEqual(len(purchases), stops_expected)


class PlannerAgainstReferenceSolversTests(SimpleTestCase):
    """Random small integer instances, deliberately with few distinct prices so ties are common."""

    PENALTIES = (0.0, TINY, 2.0, 7.0, 40.0)

    def random_instance(self, rnd):
        rng = rnd.randint(6, 20)
        total = rnd.randint(rng + 1, rng * 4)
        count = rnd.randint(0, min(9, total - 1))
        positions = sorted(rnd.sample(range(1, total), count))
        stations = [(position, rnd.randint(1, 5)) for position in positions]
        start_range = rnd.choice([rng, rng, rnd.randint(1, rng)])
        return stations, total, rng, start_range

    def test_cost_plus_penalty_matches_a_brute_force_solver_for_every_penalty(self):
        rnd = random.Random(2024)
        feasible = 0
        for _ in range(700):
            stations, total, rng, start_range = self.random_instance(rnd)
            for penalty in self.PENALTIES:
                context = f"{stations=} {total=} {rng=} {start_range=} {penalty=}"
                expected = brute_force_cost(stations, total, rng, start_range, penalty)
                if expected is None:
                    with self.assertRaises(UnreachableDestination, msg=context):
                        plan(stations, total, rng, penalty=penalty, start_range=start_range)
                    continue
                feasible += 1
                purchases = plan(stations, total, rng, penalty=penalty, start_range=start_range)
                self.assertAlmostEqual(fuel_cost(purchases) + penalty * len(purchases), expected, places=6, msg=context)
        self.assertGreater(feasible, 1500)  # the random instances really exercise the planner

    def test_without_a_penalty_it_matches_the_classic_greedy_and_never_uses_more_stops(self):
        rnd = random.Random(7)
        for _ in range(1000):
            stations, total, rng, start_range = self.random_instance(rnd)
            classic = classic_greedy(stations, total, rng, start_range)
            if classic is None:
                continue
            context = f"{stations=} {total=} {rng=} {start_range=}"
            purchases = plan(stations, total, rng, penalty=TINY, start_range=start_range)
            self.assertAlmostEqual(fuel_cost(purchases), classic[0], places=4, msg=context)
            self.assertLessEqual(len(purchases), classic[1], msg=context)

    def test_plans_are_physically_valid(self):
        rnd = random.Random(99)
        for _ in range(1000):
            stations, total, rng, start_range = self.random_instance(rnd)
            penalty = rnd.choice(self.PENALTIES)
            try:
                purchases = plan(stations, total, rng, penalty=penalty, start_range=start_range)
            except UnreachableDestination:
                continue
            context = f"{stations=} {total=} {rng=} {start_range=} {penalty=}"
            supply, last_position = start_range, -1
            for purchase in purchases:
                position = purchase.candidate.position_miles
                self.assertGreater(position, last_position, msg=context)
                self.assertEqual(purchase.arrival_miles, supply - position, msg=context)
                self.assertGreaterEqual(purchase.arrival_miles, 0, msg=context)
                self.assertGreater(purchase.buy_miles, 0, msg=context)
                self.assertLessEqual(purchase.arrival_miles + purchase.buy_miles, rng, msg=context)
                supply += purchase.buy_miles
                last_position = position
            self.assertEqual(supply, max(total, start_range), msg=context)
