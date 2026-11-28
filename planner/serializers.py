from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    """Input of ``/api/route/``: two places in the USA, as "City, ST", an address or "lat,lng"."""

    start = serializers.CharField(max_length=200, help_text='e.g. "New York, NY", an address or "40.71,-74.00"')
    finish = serializers.CharField(max_length=200, help_text='e.g. "Los Angeles, CA"')
