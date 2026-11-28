from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from planner.errors import GeocodingUnavailable, LocationNotFound, OutsideUnitedStates
from planner.importer import append_overrides, build_stations, import_stations, read_overrides
from planner.services.calls import CallLog
from planner.services.geocoding import nominatim_search
from planner.services.places import US_STATE_NAMES, normalize_place_name

STATE_FULL_NAMES = {abbreviation: name.title() for name, abbreviation in US_STATE_NAMES.items()}


class Command(BaseCommand):
    help = "Load the fuel stations from the price file into the database (replaces what is stored)."

    def add_arguments(self, parser):
        parser.add_argument("--prices", type=Path, default=settings.FUEL_PRICES_CSV, help="OPIS price CSV.")
        parser.add_argument(
            "--resolve-missing",
            action="store_true",
            help=(
                "Look cities that are missing from the gazetteer up on Nominatim (one request per second) "
                "and remember the answers in data/place_overrides.csv."
            ),
        )
        parser.add_argument("--dry-run", action="store_true", help="Parse and report, do not touch the database.")

    def handle(self, *args, prices, resolve_missing, dry_run, **options):
        build = build_stations(prices)
        if resolve_missing and build.unlocated:
            self._resolve_with_nominatim(build.unlocated)
            build = build_stations(prices)

        self.stdout.write(
            f"Read {build.rows_read:,} rows: {build.rows_outside_us:,} outside the USA skipped, "
            f"{build.duplicate_rows_merged:,} duplicate rows merged (lowest price kept)."
        )
        if build.rows_invalid:
            self.stdout.write(
                self.style.WARNING(
                    f"{build.rows_invalid:,} rows with an unreadable truck stop id or price were skipped."
                )
            )
        self.stdout.write(f"Located {len(build.stations):,} stations by: {dict(build.located_by)}")
        if build.unlocated:
            skipped = sum(build.unlocated.values())
            self.stdout.write(
                self.style.WARNING(
                    f"{skipped:,} stations in {len(build.unlocated):,} cities could not be located and are skipped "
                    "(run with --resolve-missing to look them up)."
                )
            )
        if not dry_run:
            import_stations(build=build)
            self.stdout.write(self.style.SUCCESS(f"Stored {len(build.stations):,} fuel stations."))

    def _resolve_with_nominatim(self, unlocated):
        already_tried = read_overrides(settings.PLACE_OVERRIDES_CSV)
        todo = sorted(pair for pair in unlocated if (pair[1], normalize_place_name(pair[0])) not in already_tried)
        calls, rows = CallLog(), []
        for number, (city, state) in enumerate(todo, start=1):
            try:
                found = nominatim_search(f"{city}, {state}, USA", calls)
                # Guard against a same-named town in another state.
                if STATE_FULL_NAMES[state].casefold() not in found.label.casefold():
                    raise LocationNotFound("different state")
                rows.append((state, city, f"{found.lat:.5f}", f"{found.lng:.5f}", "nominatim"))
                outcome = f"{found.lat:.4f}, {found.lng:.4f}"
            except (LocationNotFound, OutsideUnitedStates):
                rows.append((state, city, "", "", "unresolved"))
                outcome = "not found"
            except GeocodingUnavailable:
                outcome = "geocoder unavailable (will retry next time)"
            self.stdout.write(f"[{number}/{len(todo)}] {city}, {state}: {outcome}")
        append_overrides(settings.PLACE_OVERRIDES_CSV, rows)
        self.stdout.write(f"Saved {len(rows)} answers to {settings.PLACE_OVERRIDES_CSV}")
