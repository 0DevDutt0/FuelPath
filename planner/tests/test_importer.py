import tempfile
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase, TestCase

from planner.importer import append_overrides, build_stations, import_stations, read_overrides
from planner.models import FuelStation
from planner.services.places import Place, PlaceIndex

HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"


def price_file(folder, *rows):
    path = Path(folder) / "prices.csv"
    path.write_text(HEADER + "".join(row + "\n" for row in rows), encoding="utf-8")
    return path


PLACES = PlaceIndex(
    {
        ("TX", "DALLAS"): Place(32.78, -96.80, "place"),
        ("OK", "BIG CABIN"): Place(36.54, -95.22, "cousub"),
        ("IL", "EFFINGHAM"): Place(39.12, -88.54, "place"),
    }
)


class BuildStationsTests(SimpleTestCase):
    def build(self, *rows, overrides=None):
        with tempfile.TemporaryDirectory() as folder:
            return build_stations(price_file(folder, *rows), PLACES, overrides or {})

    def test_duplicates_collapse_to_the_lowest_price_and_its_name(self):
        build = self.build(
            "7,PILOT TRAVEL CENTER #1,I-35 EXIT 1,Dallas,TX,10,3.499",
            "7,PILOT #1,I-35 EXIT 1,Dallas,TX,10,3.29966666",
            "7,PILOT TRAVEL CENTER #1,I-35 EXIT 1,Dallas,TX,10,3.399",
        )
        self.assertEqual(len(build.stations), 1)
        self.assertEqual(build.duplicate_rows_merged, 2)
        station = build.stations[0]
        self.assertEqual(station.price, Decimal("3.300"))
        self.assertEqual(station.name, "PILOT #1")

    def test_canadian_rows_are_skipped_and_counted(self):
        build = self.build(
            "1,A,I-35,Dallas,TX,10,3.1",
            "2,B,HWY 401,Toronto,ON,11,1.9",
            "3,C,HWY 1,Calgary,AB,12,2.0",
        )
        self.assertEqual([s.opis_id for s in build.stations], [1])
        self.assertEqual((build.rows_read, build.rows_outside_us), (3, 2))

    def test_cities_are_trimmed_and_located_by_source(self):
        overrides = {("IL", "GOTHAM"): (40.0, -89.0)}
        build = self.build(
            "1,A,I-35,Dallas,TX,10,3.1",
            "2,B,I-44,Big Cabin,OK,10,3.2",
            "3,C,I-57,Effing Ham   ,IL,10,3.3",  # spacing variant, padded with blanks like the real file
            "4,D,I-90,Gotham,IL,10,3.4",
            "5,E,I-90,Nowhere,IL,10,3.5",
            "6,F,I-90,Effngham,IL,10,3.6",  # a typo is NOT guessed at
            overrides=overrides,
        )
        by_id = {s.opis_id: s for s in build.stations}
        self.assertEqual(
            {i: s.location_source for i, s in by_id.items()},
            {1: "place", 2: "cousub", 3: "spacing", 4: "override"},
        )
        self.assertEqual(by_id[3].city, "Effing Ham")
        self.assertEqual((by_id[4].latitude, by_id[4].longitude), (40.0, -89.0))
        self.assertEqual(build.unlocated, {("Nowhere", "IL"): 1, ("Effngham", "IL"): 1})

    def test_a_city_the_geocoder_could_not_find_stays_unlocated(self):
        build = self.build("1,A,I-90,Nowhere,IL,10,3.5", overrides={("IL", "NOWHERE"): None})
        self.assertEqual(build.stations, [])
        self.assertEqual(build.unlocated, {("Nowhere", "IL"): 1})

    def test_a_failed_lookup_marker_never_hides_a_gazetteer_match(self):
        build = self.build("1,A,I-35,Dallas,TX,10,3.1", overrides={("TX", "DALLAS"): None})
        self.assertEqual([(s.opis_id, s.location_source) for s in build.stations], [(1, "place")])

    def test_rows_with_an_unreadable_id_or_price_are_skipped_and_counted(self):
        build = self.build(
            "1,A,I-35,Dallas,TX,10,3.1",
            "abc,B,I-35,Dallas,TX,10,3.1",  # id is not a number
            "3,C,I-35,Dallas,TX,10,",  # no price
            "4,D,I-35,Dallas,TX,10,n/a",  # price is not a number
            "5,E,I-35,Dallas,TX,10,0",  # a price of zero is not a price
            "6,F,I-35,Dallas,TX,10,-2.5",
            "7,G,I-35,Dallas,TX,10,NaN",
            "8,H,I-35,Dallas,TX,10,3.4,an,extra,field",  # more fields than the header: extras are ignored
        )
        self.assertEqual(sorted(s.opis_id for s in build.stations), [1, 8])
        self.assertEqual((build.rows_read, build.rows_invalid, build.duplicate_rows_merged), (8, 6, 0))

    def test_a_file_without_the_expected_columns_is_rejected_with_a_clear_message(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wrong.csv"
            path.write_text("City,State,Price\nDallas,TX,3.1\n", encoding="utf-8")
            with self.assertRaisesMessage(ValueError, "missing column(s) OPIS Truckstop ID"):
                build_stations(path, PLACES, {})

    def test_prices_are_rounded_to_a_tenth_of_a_cent(self):
        build = self.build("1,A,I-35,Dallas,TX,10,3.00733333", "2,B,I-35,Dallas,TX,10,3.2865")
        self.assertEqual([s.price for s in build.stations], [Decimal("3.007"), Decimal("3.287")])


class OverridesFileTests(SimpleTestCase):
    def test_round_trip_including_unresolved_markers(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "overrides.csv"
            self.assertEqual(read_overrides(path), {})
            append_overrides(path, [("GA", "Ellabell", "32.12354", "-81.48567", "nominatim")])
            append_overrides(path, [("IL", "Nowhere", "", "", "unresolved")])
            overrides = read_overrides(path)
        self.assertEqual(overrides[("GA", "ELLABELL")], (32.12354, -81.48567))
        self.assertIsNone(overrides[("IL", "NOWHERE")])


class ImportStationsTests(TestCase):
    def test_import_replaces_the_stored_stations_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = price_file(folder, "1,A,I-35,Dallas,TX,10,3.1", "2,B,I-44,Big Cabin,OK,10,3.2")
            for _ in range(2):
                build = import_stations(price_csv=path, places=PLACES, overrides={})
                self.assertEqual(len(build.stations), 2)
                self.assertEqual(FuelStation.objects.count(), 2)
        station = FuelStation.objects.get(opis_id=2)
        self.assertEqual((station.city, station.state, station.price), ("Big Cabin", "OK", Decimal("3.200")))
        self.assertEqual(station.location_source, "cousub")
