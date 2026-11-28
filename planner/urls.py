from django.urls import path
from django.views.generic import TemplateView

from . import views

app_name = "planner"

urlpatterns = [
    path("", TemplateView.as_view(template_name="planner/map.html"), name="map"),
    path("api/route/", views.RouteView.as_view(), name="route"),
    path("api/health/", views.health, name="health"),
]
