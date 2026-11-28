import io
import zipfile
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from planner.services.places import build_place_rows, read_gazetteer, write_place_rows

CENSUS_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{year}_Gazetteer/{year}_Gaz_{kind}_national.zip"


class Command(BaseCommand):
    help = (
        "Download the US Census gazetteers (places + county subdivisions) and write data/us_places.csv, "
        "the offline lookup table that turns 'City, ST' into coordinates."
    )

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int, default=2025, help="Gazetteer vintage (default: 2025).")
        parser.add_argument("--output", type=Path, default=settings.PLACES_CSV)

    def handle(self, *args, year, output, **options):
        tables = {}
        for kind in ("place", "cousubs"):
            url = CENSUS_URL.format(year=year, kind=kind)
            self.stdout.write(f"Downloading {url}")
            tables[kind] = self._download(url)
            self.stdout.write(f"  {len(tables[kind]):,} records")
        rows = build_place_rows(tables["place"], tables["cousubs"])
        count = write_place_rows(rows, output)
        self.stdout.write(self.style.SUCCESS(f"Wrote {count:,} place names to {output}"))

    def _download(self, url: str) -> list[dict[str, str]]:
        try:
            response = requests.get(url, timeout=120, headers={"User-Agent": settings.HTTP_USER_AGENT})
            response.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                member = next(name for name in archive.namelist() if name.lower().endswith(".txt"))
                with archive.open(member) as raw:  # read in memory: nothing from the archive touches the disk
                    return list(read_gazetteer(io.TextIOWrapper(raw, encoding="utf-8")))
        except (requests.RequestException, zipfile.BadZipFile, StopIteration) as error:
            raise CommandError(f"Could not fetch {url}: {error}") from error
