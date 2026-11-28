"""
Django settings for the FuelPath project.

Everything environment-specific is read from environment variables (see ``.env.example``);
the defaults are safe for local development and for running the test-suite.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


# --------------------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------------------
DEBUG = env_bool("DJANGO_DEBUG", True)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is off.")
    SECRET_KEY = "django-insecure-local-development-key-do-not-use-in-production"

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "fuelpath.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "fuelpath.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Routes and geocodes are cached here so that repeating a request costs zero external calls.
# LocMemCache is per-process; point this at Redis/Memcached when running several workers.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "fuelpath-default",
    }
}

# --------------------------------------------------------------------------------------
# Django REST framework
# --------------------------------------------------------------------------------------
REST_FRAMEWORK = {
    # Public, read-only style API: no sessions/CSRF involved.
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    # Keeps us polite towards the free routing/geocoding services behind the API.
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": os.environ.get("API_THROTTLE_RATE", "120/min")},
    "EXCEPTION_HANDLER": "planner.exceptions.api_exception_handler",
}

# --------------------------------------------------------------------------------------
# Fuel planner
# --------------------------------------------------------------------------------------
DATA_DIR = BASE_DIR / "data"
FUEL_PRICES_CSV = DATA_DIR / "fuel-prices-for-be-assessment.csv"
PLACES_CSV = DATA_DIR / "us_places.csv"
PLACE_OVERRIDES_CSV = DATA_DIR / "place_overrides.csv"

# The vehicle from the brief: 500 miles on a full tank at 10 mpg (= a 50 gallon tank).
VEHICLE_RANGE_MILES = 500
VEHICLE_MPG = 10

# A station counts as "on the route" when it lies within this many miles of it. Station
# coordinates are city centroids, so the narrowest band is tried first and the planner only
# widens the search when a gap longer than the vehicle's range would otherwise remain.
CORRIDOR_TIERS_MILES = (10, 25, 50)
# What one refuel stop is assumed to cost (driver time + detour), in dollars. It only decides between
# plans; it is never added to the fuel cost the API reports. 0 gives the plain cheapest-fuel plan, which
# stops every few miles to save a few cents where prices drift (see the README for a comparison).
STOP_PENALTY_USD = float(os.environ.get("STOP_PENALTY_USD", "10"))
ROUTE_SAMPLE_SPACING_MILES = 1.0
# Upper bound for the number of vertices of the GeoJSON route line returned to clients.
ROUTE_GEOMETRY_MAX_POINTS = 3000
# The fuel in the starting tank is priced at the median of this many stations nearest the start.
STARTING_TANK_PRICE_SAMPLE = 10

# Routing: OSRM-compatible servers, tried in order (the 2nd is only used when the 1st fails).
ROUTING_BASE_URLS = env_list(
    "OSRM_BASE_URLS",
    "https://router.project-osrm.org,https://routing.openstreetmap.de/routed-car",
)
ROUTING_TIMEOUT = (3.05, 12)  # (connect, read) seconds; with the fallback server a double failure takes ~30 s
ROUTE_CACHE_SECONDS = 24 * 3600

# Geocoding: "City, ST" and "lat,lng" are resolved offline; Nominatim is the fallback.
NOMINATIM_URL = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
NOMINATIM_MIN_INTERVAL_SECONDS = 1.1  # usage policy: at most one request per second
GEOCODE_TIMEOUT = (3.05, 10)
GEOCODE_CACHE_SECONDS = 7 * 24 * 3600
GEOCODE_MISS_CACHE_SECONDS = 10 * 60  # remembering "not found" keeps typos from hammering the free service
# Generic client name (Nominatim's policy requires one); never put personal details here.
HTTP_USER_AGENT = os.environ.get("HTTP_USER_AGENT", "route-planner-client/1.0")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {
        "planner": {
            "handlers": ["console"],
            "level": os.environ.get("PLANNER_LOG_LEVEL", "INFO"),
            "propagate": False,
        }
    },
}
