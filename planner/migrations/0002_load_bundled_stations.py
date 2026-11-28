"""Fill the stations table from the bundled OPIS price file, so ``migrate`` is the only setup step."""

from django.db import migrations


def load_bundled_stations(apps, schema_editor):
    from planner.importer import import_stations

    import_stations(model=apps.get_model("planner", "FuelStation"))


class Migration(migrations.Migration):
    dependencies = [("planner", "0001_initial")]

    operations = [migrations.RunPython(load_bundled_stations, migrations.RunPython.noop)]
