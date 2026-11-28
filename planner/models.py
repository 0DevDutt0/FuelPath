from django.db import models


class FuelStation(models.Model):
    """A truck stop from the OPIS price file, with an approximate location."""

    class LocationSource(models.TextChoices):
        PLACE = "place", "Census place centroid"
        SUBDIVISION = "cousub", "Census county-subdivision centroid"
        ALIAS = "alias", "Census centroid (alternate name)"
        SPACING = "spacing", "Census centroid (spelling differs only in spaces)"
        OVERRIDE = "override", "Geocoded once with Nominatim"

    opis_id = models.PositiveIntegerField(unique=True, help_text="OPIS truck stop id from the price file.")
    name = models.CharField(max_length=150)
    address = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    price = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        help_text="USD per gallon. When the file lists a stop several times, the lowest price is kept.",
    )
    latitude = models.FloatField()
    longitude = models.FloatField()
    location_source = models.CharField(max_length=10, choices=LocationSource, default=LocationSource.PLACE)

    class Meta:
        ordering = ["opis_id"]
        indexes = [models.Index(fields=["state", "city"])]
        verbose_name = "fuel station"

    def __str__(self) -> str:
        return f"{self.name} - {self.city}, {self.state} (${self.price}/gal)"
