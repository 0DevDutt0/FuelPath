import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from planner.services.places import (
    PlaceIndex,
    build_place_rows,
    get_place_index,
    normalize_place_name,
    read_gazetteer,
    split_city_state,
    strip_legal_suffix,
    write_place_rows,
)


def record(name, state="OH", lat=40.0, lng=-83.0, funcstat="A", area="10.0"):
    return {
        "USPS": state,
        "NAME": name,
        "FUNCSTAT": funcstat,
        "ALAND_SQMI": area,
        "INTPTLAT": str(lat),
        "INTPTLONG": str(lng),
    }


class NormalizeTests(SimpleTestCase):
    def test_abbreviations_punctuation_and_accents(self):
        self.assertEqual(normalize_place_name("St. Louis"), "SAINT LOUIS")
        self.assertEqual(normalize_place_name("Mt. Pleasant"), "MOUNT PLEASANT")
        self.assertEqual(normalize_place_name("Ft Worth"), "FORT WORTH")
        self.assertEqual(normalize_place_name("Sault Ste. Marie"), "SAULT SAINTE MARIE")
        self.assertEqual(normalize_place_name("Coeur d'Alene"), "COEUR DALENE")
        self.assertEqual(normalize_place_name("Winston-Salem"), "WINSTON SALEM")
        self.assertEqual(normalize_place_name("Cañon City"), "CANON CITY")
        self.assertEqual(normalize_place_name("  Fort   Smith "), "FORT SMITH")

    def test_legal_suffixes_are_removed_once(self):
        self.assertEqual(strip_legal_suffix("Boise City city"), "Boise City")
        self.assertEqual(strip_legal_suffix("Lake City city"), "Lake City")
        self.assertEqual(strip_legal_suffix("Mount Jackson town"), "Mount Jackson")
        self.assertEqual(strip_legal_suffix("Canton charter township"), "Canton")
        self.assertEqual(strip_legal_suffix("Abanda CDP"), "Abanda")
        self.assertEqual(strip_legal_suffix("Autaugaville CCD"), "Autaugaville")
        self.assertEqual(
            strip_legal_suffix("Nashville-Davidson metropolitan government (balance)"), "Nashville-Davidson"
        )
        self.assertEqual(strip_legal_suffix("Albany"), "Albany")


class SplitCityStateTests(SimpleTestCase):
    def test_accepted_forms(self):
        cases = {
            "New York, NY": ("New York", "NY"),
            "los angeles, california": ("los angeles", "CA"),
            "Chicago IL": ("Chicago", "IL"),
            "Austin, TX 78701, USA": ("Austin", "TX"),
            "Portland, OR, United States": ("Portland", "OR"),
            "Washington, District of Columbia": ("Washington", "DC"),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(split_city_state(text), expected)

    def test_things_that_are_not_a_city_and_state(self):
        for text in (
            "Springfield",
            "Paris, France",
            "1600 Pennsylvania Ave NW, Washington, DC",
            "Empire State Building",
        ):
            with self.subTest(text=text):
                self.assertIsNone(split_city_state(text))


class BuildPlaceRowsTests(SimpleTestCase):
    def rows(self, places, subdivisions=()):
        return {(s, k): (lat, lng, source) for s, k, lat, lng, source in build_place_rows(places, subdivisions)}

    def test_incorporated_place_beats_cdp_and_place_beats_subdivision(self):
        rows = self.rows(
            [record("Lakeview CDP", funcstat="S", lat=1.0), record("Lakeview city", lat=2.0)],
            [record("Lakeview town", lat=3.0)],
        )
        self.assertEqual(rows[("OH", "LAKEVIEW")], (2.0, -83.0, "place"))

    def test_bigger_area_breaks_ties(self):
        rows = self.rows([record("Salem village", lat=1.0, area="2"), record("Salem city", lat=2.0, area="30")])
        self.assertEqual(rows[("OH", "SALEM")][0], 2.0)

    def test_alternate_names_only_fill_gaps(self):
        rows = self.rows(
            [
                record("Boise City city", state="ID", lat=43.6),
                record("Nashville-Davidson metropolitan government (balance)", state="TN", lat=36.1),
                record("Boise city", state="OH", lat=9.0),  # a real "Boise" elsewhere keeps its own key
            ]
        )
        self.assertEqual(rows[("ID", "BOISE CITY")][2], "place")
        self.assertEqual(rows[("ID", "BOISE")], (43.6, -83.0, "alias"))
        self.assertEqual(rows[("TN", "NASHVILLE")][2], "alias")
        self.assertEqual(rows[("OH", "BOISE")][2], "place")

    def test_territories_are_skipped(self):
        self.assertEqual(self.rows([record("San Juan zona urbana", state="PR")]), {})


class GazetteerFileTests(SimpleTestCase):
    def test_reads_pipe_delimited_files_with_padded_headers(self):
        lines = ["USPS|NAME|INTPTLAT|INTPTLONG   ", "AL|Abbeville city|31.5|-85.2   ", ""]
        self.assertEqual(
            list(read_gazetteer(lines)),
            [{"USPS": "AL", "NAME": "Abbeville city", "INTPTLAT": "31.5", "INTPTLONG": "-85.2"}],
        )

    def test_csv_round_trip_and_lookups(self):
        rows = build_place_rows([record("Springfield city", lat=39.8, lng=-89.6), record("Dayton city")], [])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "places.csv"
            self.assertEqual(write_place_rows(rows, path), 2)
            index = PlaceIndex.from_csv(path)
        self.assertEqual(len(index), 2)
        place = index.lookup("springfield", "oh")
        self.assertEqual((place.lat, place.lng, place.source), (39.8, -89.6, "place"))
        self.assertIsNone(index.lookup("Springfield", "IL"))
        self.assertIsNone(index.lookup("Day ton", "OH"))
        self.assertEqual(index.lookup_ignoring_spaces("Day ton", "OH").lat, 40.0)  # spacing only
        self.assertIsNone(index.lookup_ignoring_spaces("Dayten", "OH"))  # a typo is not silently "corrected"
        self.assertIsNone(index.lookup_ignoring_spaces("Cleveland", "OH"))


class BundledPlacesTests(SimpleTestCase):
    """The shipped data/us_places.csv resolves well-known cities to the right neighbourhood."""

    def test_well_known_cities(self):
        index = get_place_index()
        self.assertGreater(len(index), 40_000)
        expected = {
            ("New York", "NY"): (40.7, -74.0),
            ("Los Angeles", "CA"): (34.05, -118.25),
            ("Chicago", "IL"): (41.85, -87.65),
            ("St. Louis", "MO"): (38.63, -90.24),
            ("Boise", "ID"): (43.6, -116.2),
            ("Washington", "DC"): (38.9, -77.0),
        }
        for (city, state), (lat, lng) in expected.items():
            with self.subTest(city=city):
                place = index.lookup(city, state)
                self.assertIsNotNone(place)
                self.assertAlmostEqual(place.lat, lat, delta=0.25)
                self.assertAlmostEqual(place.lng, lng, delta=0.25)

    def test_settings_point_at_the_bundled_file(self):
        self.assertTrue(Path(settings.PLACES_CSV).exists())
