from django.contrib import admin

from .models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "state", "price", "location_source")
    list_filter = ("state", "location_source")
    search_fields = ("name", "city", "address")
    ordering = ("state", "city", "name")
