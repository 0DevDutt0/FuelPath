# FuelPath

![FuelPath banner: a US map with a route from Los Angeles to New York and fuel stops, an example trip result, feature highlights and tech stack labels.](Demo/Thumbnail.png)

**Intelligent Route Planning & Cost-Optimized Fuel Stops**

Plan a drive between two places in the USA and get the **cheapest fuel stops along the route**, the **total fuel cost**,
and a **map**. The truck has a 500-mile range and does 10 mpg; prices come from the supplied OPIS price file.

* **Django 6.1** + Django REST framework, one app (`planner`).
* **One routing call per new route** (free [OSRM](https://project-osrm.org/) API, no key). Repeating a route costs
  **zero** external calls, and `"City, ST"` / `lat,lng` inputs need **no geocoding call** either.
* Optimal planner: dynamic programming over the fuel in the tank, checked against a brute-force solver.
* An interactive map page (`/`) and a Postman collection with a map visualizer.

```
GET /api/route/?start=New York, NY&finish=Los Angeles, CA
-> 2,810 mi, 50 h 19 m, 6 fuel stops, $870.85 of fuel, route + stops as GeoJSON
```

## Demo

The map page at each step of a trip. The screenshots were taken with Playwright at 1440 × 900.

**Video.** A 24-second walkthrough of the same flow, with the screens recreated in motion: [Watch the demo (MP4)](Demo/demo.mp4)

**1. Start.** The empty planner, before a trip is entered.

![Start: the empty trip planner beside the map](Demo/01-start.png)

**2. Planning.** The button reads "Planning route…" while the request runs.

![Planning: the Plan route button shows Planning route with a loading skeleton below](Demo/02-planning.png)

**3. Result.** The trip summary, route and fuel stops for New York to Los Angeles.

![Result: trip summary and the route on the map](Demo/03-result.png)

**4. Stop selected.** Selecting a stop moves the map to it and opens its popup.

![Stop selected: the map centered on stop 3 with its popup open](Demo/04-stop-selected.png)

**5. Same trip again.** The route comes from the cache, so the call counts show zero routing calls.

![Cached: the facts line shows zero routing calls and the cached route](Demo/05-cached.png)

**6. Error.** Seattle to San Diego has no fuel station on part of the route within one tank's range, so the page says so instead of making up a plan.

![Error: a card explaining that no fuel station covers part of the route](Demo/06-error.png)

## Quick start

Requires Python 3.12+ (Django 6.1 needs it).

```bash
git clone https://github.com/0DevDutt0/FuelPath.git
cd FuelPath
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate             # creates the SQLite DB and loads the 6,626 stations
python manage.py runserver
```

* Map page: <http://127.0.0.1:8000/>
* API: `curl "http://127.0.0.1:8000/api/route/?start=Chicago,%20IL&finish=Dallas,%20TX"`
* Tests: `python manage.py test` (no network needed) · Lint: `pip install -r requirements-dev.txt && ruff check .`

## The API

`GET /api/route/?start=...&finish=...` (or `POST` the same two fields as JSON). Each place can be:

| Input | Example | Cost |
|---|---|---|
| City and state | `Los Angeles, CA` / `Chicago IL` | offline lookup, **0 calls** |
| Coordinates | `40.7128,-74.0060` | **0 calls** |
| Anything else (street address, landmark) | `1600 Pennsylvania Ave NW, Washington, DC` | 1 Nominatim call, then cached |

### Response (trimmed; `fuel_stops` and `map` are cut down here)

```jsonc
{
  "start":  { "query": "New York, NY", "label": "New York, NY", "lat": 40.66271, "lng": -73.93868, "resolved_by": "gazetteer" },
  "finish": { "query": "Los Angeles, CA", "label": "Los Angeles, CA", "lat": 34.01939, "lng": -118.41083, "resolved_by": "gazetteer" },
  "route":  { "distance_miles": 2810.5, "duration_hours": 50.31, "provider": "router.project-osrm.org" },
  "total_fuel_cost_usd": 870.85,                    // <- the money spent on fuel for the whole trip
  "fuel": {
    "vehicle": { "range_miles": 500.0, "mpg": 10.0, "tank_gallons": 50.0 },
    "trip_gallons": 281.049,                        // distance / mpg
    "average_price_per_gallon": 3.099,
    "starting_tank": { "gallons_used": 50.0, "price_per_gallon": 3.304, "cost_usd": 165.2 },
    "purchased_at_stops": { "stops": 6, "gallons": 231.049, "cost_usd": 705.65 }
  },
  "fuel_stops": [
    {
      "stop": 1,
      "station": { "id": 72445, "name": "SHEETZ #639", "address": "I-80 Exit 223", "city": "Youngstown", "state": "OH" },
      "location": { "lat": 41.09909, "lng": -80.6459, "accuracy": "city-level" },
      "price_per_gallon": 3.059,
      "mile_marker": 396.0,                         // miles from the start, along the route
      "miles_from_previous_stop": 396.0,
      "distance_from_route_miles": 3.8,
      "fuel_on_arrival_gallons": 10.4,
      "gallons_purchased": 35.7,
      "cost_usd": 109.21
    }
    // ...5 more
  ],
  "map": { "type": "FeatureCollection", "features": [ /* route LineString + start, finish and fuel_stop Points */ ] },
  "map_url": "http://127.0.0.1:8000/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA",
  "assumptions": [ /* the assumptions below, in plain English */ ],
  "meta": {
    "external_api_calls": { "routing_api": 1, "geocoding_api": 0, "total": 1, "served_from_cache": [] },
    "stations_considered": 459, "corridor_miles": 10.0, "stop_penalty_usd": 10.0,
    "timings_ms": { "geocoding": 75.1, "routing": 1135.1, "planning": 76.6, "total": 1286.9 }
  }
}
```

* `?format=geojson` returns only the `map` as `application/geo+json` (paste it into [geojson.io](https://geojson.io)).
* `map_url` opens the interactive map for the same trip; it reuses the cached route.
* `meta.external_api_calls` shows what each request cost, so the "few external calls" requirement can be audited.
* `GET /api/health/` reports the number of loaded stations.

### Errors

Every error has the same shape, `{"error": {"code", "message", "details"}}`:

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_request` | `start` / `finish` missing or blank |
| 422 | `location_not_found` · `outside_united_states` · `same_location` | the places cannot be used |
| 422 | `no_route` | no drivable road between them |
| 422 | `fuel_gap_too_large` | part of the route has no station within one tank's range (the message gives the mile markers) |
| 429 | `rate_limited` | more than 120 requests/min from one client |
| 502 | `routing_unavailable` · `geocoding_unavailable` | the free upstream service failed |
| 503 | `station_data_missing` | the stations table is empty (run `migrate`) |

## How a request is served

```
"City, ST" ──► offline Census gazetteer ─┐
lat,lng   ───────────────────────────────┼─► start/finish ──► OSRM (1 call, cached 24 h) ──► full road geometry,
free text ──► Nominatim (1 call, cached) ┘                                                  distance, drive time
                                                                                                │
  stations (in memory, numpy) ──► keep those within 10 mi of the route (25 / 50 only if needed) ◄┘
                                                                                                │
                                           cheapest fuel plan (DP) ──► costs, GeoJSON, JSON response
```

* The route comes back from **one** OSRM request with `overview=full`; the geometry is decoded with a vectorised
  polyline decoder and thinned (Douglas-Peucker) to at most 3,000 points for the response.
* The stations live in the database but are loaded **once per process** into numpy arrays, so a request never hits the
  database. A grid pre-filter plus vectorised distance maths finds the stations along the route in a few milliseconds.
* Two OSRM servers are configured; the second (`routing.openstreetmap.de`) is only called if the first fails.

**Speed** (local dev server, public OSRM demo server, measured with 15 repeats per route):

| Route | New route, typical (1 routing call) | Repeated (cached, 0 calls): median / max | Of which planning |
|---|---|---|---|
| Chicago → Dallas, 962 mi | 0.2 - 0.5 s | 17 / 21 ms | 14 ms |
| Boston → Atlanta, 1,096 mi | 0.2 - 0.4 s | 29 / 52 ms | 23 ms |
| New York → Los Angeles, 2,811 mi | 0.8 - 1.3 s | 79 / 100 ms | 71 ms |

The wait for a new route is the OSRM request itself; everything this project does (decode, corridor search, optimal plan,
JSON) is 14-71 ms.

## The fuel-stop planner

**Model.** The truck leaves with a full tank (500 miles). Fuel is bought only at stations on the route, at one price per
station, and the tank holds 500 miles' worth. The planner (`planner/services/fuel.py`) minimises
*fuel cost + `STOP_PENALTY_USD` per stop* with dynamic programming over the fuel in the tank (1-mile steps): for every
station it computes, with a few vectorised numpy operations, the cheapest way to arrive with `a` miles of fuel and leave
with `a'`. It then backtracks to the stops. ~460 stations take about 70 ms.

**Why a per-stop penalty?** Without it the cheapest plan stops at *every* station on stretches where prices drift upwards,
to save a few cents. The penalty stands for the driver's time and the detour (default **$10**). It only steers the choice
of stops: **it is never added to the money reported**. Live runs of this code on real routes ("min buy" is the smallest
single purchase, "fuel bought at stops" excludes the starting tank):

| Route | Penalty | Stops | Min buy | Shortest leg | Fuel bought at stops |
|---|---|---|---|---|---|
| New York → Los Angeles (2,810 mi) | $0 | 18 | 0.3 gal | 8 mi | $698.62 |
| | $2 | 7 | 17.4 gal | 174 mi | $702.49 |
| | **$10 (default)** | **6** | 18.6 gal | 377 mi | **$705.65** (+1.0%) |
| | $75 | 5 | 40.4 gal | 449 mi | $754.45 |
| Miami → Seattle (3,304 mi) | $0 | 23 | 0.1 gal | 5 mi | $849.18 |
| | **$10 (default)** | **7** | 27.5 gal | 317 mi | **$861.64** (+1.5%) |
| Chicago → Dallas (962 mi) | $0 | 4 | 1.1 gal | 11 mi | $133.22 |
| | **$10 (default)** | **1** | 46.1 gal | 478 mi | **$138.39** |

Set `STOP_PENALTY_USD=0` for the plain minimum-cost plan (the optimum of the textbook "buy just enough to reach a cheaper
station, otherwise fill up" greedy).

**How the headline cost is defined.** `total_fuel_cost_usd` is the cost of *all* the fuel the trip burns
(`distance / 10` gallons): the fuel in the starting tank (50 gal, or less on a short trip) priced at the median price of the 10
stations nearest the start, plus what is bought at the stops at the price of each station. Both parts are in the response,
so the figure for "money spent at the pump on the road" is `fuel.purchased_at_stops.cost_usd`.
A trip that fits in one tank needs no stop, and `fuel_stops` is empty.

## The data

`data/fuel-prices-for-be-assessment.csv` is used as supplied. The loader (`planner/importer.py`):

* skips the 620 rows in Canadian provinces and merges 905 duplicate rows (a truck stop listed several times keeps its
  **lowest** price): **6,626 US stations**;
* has to *place* them, because the file has no coordinates: each stop is put at the centre of its city, taken from the US
  Census Bureau gazetteer (`data/us_places.csv`, built by `python manage.py build_places`). 6,446 stations match directly
  (places, county subdivisions, alternate names, spacing differences); the 180 stations in 135 tiny places the gazetteer lacks
  were looked up **once** on Nominatim and saved in `data/place_overrides.csv` (`python manage.py load_stations
  --resolve-missing` regenerates them). Nothing is geocoded at request time for stations.

Because stations sit at city centres, `location.accuracy` is `city-level`: a stop is "in Youngstown, OH, 3.8 mi from the
route", not at an exact pump.

## Free services used

| Service | Used for | Notes |
|---|---|---|
| [OSRM](https://project-osrm.org/) demo server (+ `routing.openstreetmap.de` as fallback) | the route | no key; best-effort. Set `OSRM_BASE_URLS` to your own server for real traffic |
| [USGS National Map](https://www.usgs.gov/programs/national-geospatial-program/national-map) basemap tiles | the map page and the Postman visualizer | public-domain US data, no key; loaded by the browser, never by the API. (The public OpenStreetMap and CARTO raster tiles blocked or watermarked our requests.) |
| [Nominatim](https://nominatim.org/) | street addresses only, and one-off data preparation | ≤ 1 request/s, generic User-Agent, results cached |
| US Census gazetteer files | `build_places` (offline data build) | not used at runtime |

## Map page and Postman

* **`/`** shows the route (blue), numbered stops (orange) and a stop list; click a stop to open it on the map.
  It also accepts `/?start=...&finish=...` and is keyboard-accessible (design tokens: `design-system/fuelpath/`).
* **`postman/FuelPath.postman_collection.json`**: import it into Postman, send *1. Plan route*, and open the **Visualize** tab
  to see the route and stops on a map. Every request has tests (legs ≤ 500 mi, totals add up, ≤ 1 routing call); the error
  cases are covered too.

## Configuration

Plain environment variables (see `.env.example`). Everything has a default for local use.

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_DEBUG` / `DJANGO_SECRET_KEY` / `DJANGO_ALLOWED_HOSTS` | `true` / dev key / localhost | the secret key is required when debug is off |
| `STOP_PENALTY_USD` | `10` | what a stop is assumed to cost when comparing plans (never charged) |
| `OSRM_BASE_URLS` | public OSRM + openstreetmap.de | routing servers, tried in order |
| `API_THROTTLE_RATE` | `120/min` | per-client rate limit |
| `HTTP_USER_AGENT` | `route-planner-client/1.0` | client name sent to Nominatim: keep it generic |

Vehicle range, mpg and the corridor widths are in `fuelpath/settings.py` (`VEHICLE_RANGE_MILES`, `VEHICLE_MPG`,
`CORRIDOR_TIERS_MILES`).

## Testing

`python manage.py test` runs the whole suite offline (HTTP is faked):

* **Planner**: thousands of random small instances against an independent brute-force solver for several penalties, against the
  classic greedy, and for physical validity (tank never overfilled, never empty, fuel adds up); I also checked that breaking the
  planner on purpose makes these tests fail.
* **Geometry, places, stations, importer, geocoding, routing**: unit tests, including a brute-force check of the corridor search.
* **Data commands** (`build_places`, `load_stations --resolve-missing`): run end to end with the Census and Nominatim calls faked.
* **API**: a hand-computed 1,000-mile scenario, money identities, call counts and caching, every error code, GeoJSON output,
  throttling, and a run against the real bundled stations.

CI (`.github/workflows/ci.yml`) runs `ruff`, the Django checks and the tests.

## Project layout

```
fuelpath/              Django project (settings, urls)
planner/
  services/            fuel.py (planner), geo.py, stations.py, routing.py, geocoding.py, places.py, trip.py
  importer.py          price file -> stations table (used by the data migration and `load_stations`)
  management/commands/ build_places, load_stations
  presenters.py        TripPlan -> JSON       views.py / serializers.py / exceptions.py   the HTTP layer
  templates/planner/   the map page
  tests/
data/                  price file, Census place table, Nominatim overrides
design-system/         design tokens for the map page
postman/               Postman collection
```

## Assumptions and limitations

* **California has only 8 stations in the supplied file**, all in the south-east desert, and the Pacific Northwest is thin. A trip
  that must refuel there (for example Seattle → San Diego) gets a clear `422 fuel_gap_too_large` instead of a made-up plan.
  Routes through the central and eastern states work well.
* Stations are at city centres (see above) and only stations within 10 miles of the route are used (25 and 50 only when a
  tank's range would otherwise be exceeded). Detours are not added to the distance or the cost.
* Duplicates in the price file are merged at their lowest price; prices are used as listed (one fuel type).
* The truck starts full and may arrive with an empty tank: no safety reserve is modelled (lower `VEHICLE_RANGE_MILES` to add one).
* The cache is per process (`LocMemCache`); use Redis/Memcached when running several workers.
* The public OSRM and Nominatim servers are best-effort and rate-limited: fine for this assessment, not for production traffic.
* The data covers the lower 48 states. A route the router sends through Canada has no stations on that stretch.
