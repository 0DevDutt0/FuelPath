from urllib.parse import urlencode

from django.urls import reverse
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import BrowsableAPIRenderer, JSONRenderer
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from .presenters import build_payload
from .serializers import RouteRequestSerializer
from .services.stations import get_station_index
from .services.trip import plan_trip


class GeoJSONRenderer(JSONRenderer):
    """``?format=geojson`` returns just the map (route line + start, finish and stops) as GeoJSON."""

    media_type = "application/geo+json"
    format = "geojson"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if isinstance(data, dict) and data.get("map", {}).get("type") == "FeatureCollection":
            data = data["map"]  # errors fall through unchanged
        return super().render(data, accepted_media_type, renderer_context)


class FormatParameterWins(DefaultContentNegotiation):
    """An explicit ``?format=...`` beats the ``Accept`` header, so a JSON-only client can still ask for GeoJSON."""

    def select_renderer(self, request, renderers, format_suffix=None):
        wanted = request.query_params.get(api_settings.URL_FORMAT_OVERRIDE)
        for renderer in renderers if wanted else ():
            if renderer.format == wanted:
                return renderer, renderer.media_type
        return super().select_renderer(request, renderers, format_suffix)


class RouteView(APIView):
    """Plan the cheapest fuel stops for a drive between two places in the USA.

    ``GET /api/route/?start=New York, NY&finish=Los Angeles, CA`` or ``POST`` the same fields as JSON.
    """

    renderer_classes = [JSONRenderer, GeoJSONRenderer, BrowsableAPIRenderer]
    content_negotiation_class = FormatParameterWins

    def get(self, request):
        return self._plan(request, request.query_params)

    def post(self, request):
        return self._plan(request, request.data)

    def _plan(self, request, data):
        serializer = RouteRequestSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        start, finish = serializer.validated_data["start"], serializer.validated_data["finish"]

        plan = plan_trip(start, finish)
        map_url = (
            request.build_absolute_uri(reverse("planner:map")) + "?" + urlencode({"start": start, "finish": finish})
        )
        return Response(build_payload(plan, map_url=map_url))


@api_view(["GET"])
@throttle_classes([])
def health(request):
    """Liveness check that also proves the station data is loaded."""
    return Response({"status": "ok", "stations": len(get_station_index())})
