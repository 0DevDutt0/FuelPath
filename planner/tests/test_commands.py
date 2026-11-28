"""The data-preparation management commands, with every network call faked."""

import csv
import io
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

import requests
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings

from planner.errors import LocationNotFound
from planner.importer import read_overrides
from planner.models import FuelStation
from planner.services.geocoding import Location

HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"


def run(command, *args):
    out = io.StringIO()
    call_command(command, *args, stdout=out)
    return out.getvalue()


class LoadStationsCommandTests(TestCase):
    def test_dry_run_reports_without_touching_the_database(self):
        before = FuelStation.objects.count()

        output = run("load_stations", "--dry-run")

        self.assertRegex(output, r"Read [\d,]+ rows: [\d,]+ outside the USA skipped")
        self.assertRegex(output, r"Located [\d,]+ stations by")
        self.assertEqual(FuelStation.objects.count(), before)

    def test_loads_a_price_file_into_the_database(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prices.csv"
            path.write_text(HEADER + "1,A,I-35,Dallas,TX,10,3.1\n2,B,I-44,Big Cabin,OK,10,3.2\n", encoding="utf-8")
            output = run("load_stations", "--prices", str(path))

        self.assertIn("Stored 2 fuel stations", output)
        self.assertEqual(sorted(FuelStation.objects.values_list("opis_id", flat=True)), [1, 2])

    def test_resolve_missing_asks_nominatim_once_per_city_and_remembers_the_answer(self):
        def nominatim(query, calls):
            if "Ellabell" in query:
                return Location(query, "Ellabell, Bryan County, Georgia, United States", 32.12, -81.48, "nominatim")
            if "Elsewhere" in query:  # a same-named town in a different state must not be accepted
                return Location(query, "Elsewhere, Ohio, United States", 40.0, -82.0, "nominatim")
            raise LocationNotFound("nothing there")

        rows = (
            "1,A,I-35,Dallas,TX,10,3.1\n"
            "2,B,I-16,Ellabell,GA,10,3.2\n"
            "3,C,I-70,Elsewhere,GA,10,3.3\n"
            "4,D,I-75,Atlantis,GA,10,3.4\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            prices, overrides_file = Path(folder) / "prices.csv", Path(folder) / "overrides.csv"
            prices.write_text(HEADER + rows, encoding="utf-8")
            with (
                override_settings(PLACE_OVERRIDES_CSV=overrides_file),
                mock.patch(
                    "planner.management.commands.load_stations.nominatim_search", side_effect=nominatim
                ) as asked,
            ):
                first = run("load_stations", "--prices", str(prices), "--resolve-missing")
                self.assertEqual(asked.call_count, 3)  # only the three cities the gazetteer lacks
                stored = {s.opis_id: s.location_source for s in FuelStation.objects.all()}
                answers = read_overrides(overrides_file)

            self.assertIn("Saved 3 answers", first)
            self.assertEqual(stored, {1: "place", 2: "override"})
            self.assertEqual(answers[("GA", "ELLABELL")], (32.12, -81.48))
            self.assertIsNone(answers[("GA", "ELSEWHERE")])  # wrong state: recorded as unresolved
            self.assertIsNone(answers[("GA", "ATLANTIS")])

            with (
                override_settings(PLACE_OVERRIDES_CSV=overrides_file),
                mock.patch(
                    "planner.management.commands.load_stations.nominatim_search", side_effect=nominatim
                ) as asked,
            ):
                run("load_stations", "--prices", str(prices), "--resolve-missing")
                asked.assert_not_called()  # failed lookups are not repeated either


def census_zip(content: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("gazetteer.txt", content)
    return buffer.getvalue()


class BuildPlacesCommandTests(SimpleTestCase):
    PLACES = (
        "USPS|GEOID|NAME|LSAD|FUNCSTAT|ALAND_SQMI|INTPTLAT|INTPTLONG  \nOH|1|Dayton city|25|A|56.6|39.76|-84.19  \n"
    )
    SUBDIVISIONS = (
        "USPS|GEOID|NAME|FUNCSTAT|ALAND_SQMI|INTPTLAT|INTPTLONG  \nOH|2|Washington township|A|20.0|39.61|-84.12  \n"
    )

    def fake_get(self, url, **kwargs):
        content = census_zip(self.PLACES if "Gaz_place_" in url else self.SUBDIVISIONS)
        return mock.Mock(content=content, raise_for_status=lambda: None)

    def test_builds_the_lookup_table_from_the_two_census_files(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "places.csv"
            with mock.patch("planner.management.commands.build_places.requests.get", side_effect=self.fake_get) as get:
                output = run("build_places", "--year", "2025", "--output", str(target))
            with open(target, newline="", encoding="utf-8") as handle:
                rows = {(r["state"], r["key"]): (r["lat"], r["lng"], r["source"]) for r in csv.DictReader(handle)}

        self.assertEqual(
            [call.args[0][-34:] for call in get.call_args_list],
            [
                "2025_Gazetteer/2025_Gaz_place_national.zip"[-34:],
                "2025_Gazetteer/2025_Gaz_cousubs_national.zip"[-34:],
            ],
        )
        self.assertEqual(rows[("OH", "DAYTON")], ("39.76000", "-84.19000", "place"))
        self.assertEqual(rows[("OH", "WASHINGTON")], ("39.61000", "-84.12000", "cousub"))
        self.assertIn("Wrote 2 place names", output)

    def test_a_download_failure_is_a_clear_command_error(self):
        with (
            mock.patch(
                "planner.management.commands.build_places.requests.get", side_effect=requests.ConnectionError("down")
            ),
            self.assertRaises(CommandError) as raised,
        ):
            call_command("build_places", "--output", "unused.csv", stdout=io.StringIO())
        self.assertIn("Could not fetch", str(raised.exception))
