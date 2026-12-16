# FuelRoute

A Django REST API that plans fuel purchases along US driving routes using the supplied truck-stop fuel-price dataset. It returns a road-verified itinerary, estimated fuel expenditure, refuelling stops and an interactive map. No routing API key or account is required.

## Requirements and assumptions

| Parameter | Default |
|---|---:|
| Maximum vehicle range | 500 miles |
| Fuel economy | 10 MPG |
| Tank capacity | 50 US gallons |
| Initial tank | 100% full |
| Station search corridor | 10 miles |
| Outbound routing/geocoding call budget | 3 per request |

Total fuel cost includes the value of starting fuel consumed and purchases en route. Starting fuel is valued at the mean imported station price unless explicitly overridden. No mandatory fuel reserve is modeled. Use the default vehicle parameters for the assessment.

## Quick start — run the project locally

### Prerequisites

- Python 3.14 (the version used for testing), with `pip` and `venv`.
- Internet access for dependency installation, public OSRM routing and browser map tiles.
- No API key, account, Docker, Redis or external database is required.

### 1. Extract and enter the project

If you received the final ZIP, extract it first (macOS/Linux example):

```bash
unzip fuelroute-final-hotfix.zip -d fuelroute-final
cd fuelroute-final/fuelroute_project
```

If the repository is already extracted or cloned, simply enter the directory containing `manage.py` and `requirements.txt`.

### 2. Create the environment and install dependencies

```bash
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows PowerShell, use `py -3.14 -m venv .venv` and `.\.venv\Scripts\Activate.ps1` instead of the first two commands. The remaining Python commands are the same.

### 3. Initialize the SQLite database and import fuel prices

```bash
python manage.py migrate
python manage.py import_stations
python manage.py check
```

The original CSV is bundled at `data/fuel-prices.csv`. Both migration and import must complete before the first API request. Otherwise the database may lack the station table or station data.

### 4. Start the application

```bash
python manage.py runserver 8888
```

The API is available at `http://127.0.0.1:8888/api/route/`. Keep this terminal running. The development server is intended for local evaluation; debug mode is off by default.

### 5. Verify the application from a second terminal

```bash
curl -sS -X POST http://127.0.0.1:8888/api/route/ \
  -H 'Content-Type: application/json' \
  -d '{"start":"Los Angeles, CA","finish":"New York, NY"}'
```

Open the [interactive route map](http://127.0.0.1:8888/api/route/?start=Los%20Angeles%2C%20CA&finish=New%20York%2C%20NY&view=map) in a browser. Repeat the same API request to observe the response cache.

### 6. Run automated validation

In a second terminal, enter the project directory and activate its environment:

```bash
source .venv/bin/activate
python manage.py check
python manage.py test planner -v 2
python scripts/check_optimizer.py
python scripts/verify_submission.py --base-url http://127.0.0.1:8888
```

The first three checks do not require the development server. The final command runs the ten live-route checks and requires the server and internet access.

### Subsequent runs

Once dependencies and station data are installed, only these commands are needed from the project directory:

```bash
source .venv/bin/activate
python manage.py runserver 8888
```

Stop the server with `Ctrl+C`. Restart it after re-importing station data. If port 8888 is occupied, choose another port (for example, `8893`) and update the API URL, map URL, Postman collection and validation script's `--base-url` accordingly.

## API usage

**POST `/api/route/`** with `Content-Type: application/json`:

```bash
curl -sS -X POST http://127.0.0.1:8888/api/route/ \
  -H 'Content-Type: application/json' \
  -d '{"start":"Los Angeles, CA","finish":"New York, NY"}'
```

`GET /api/route/` also accepts query parameters. Locations may be city/state strings, `lat,lon` strings, coordinate objects (`{"lat":34.05223,"lon":-118.24368}` in POST JSON), or free-text addresses. City/state and coordinates are resolved offline where possible; unmatched free text may use Nominatim.

| Optional field | Default | Description |
|---|---:|---|
| `range_miles` | 500 | Maximum range on a full tank (50–2,000) |
| `mpg` | 10 | Miles per gallon (1–100) |
| `corridor_miles` | 10 | Maximum candidate offset (0.5–50) |
| `start_tank_percent` | 100 | Initial fuel percentage (0–100) |
| `start_price` | Dataset mean | Nonnegative starting fuel price in USD/gal |

### Response example

Selected fields from the measured Los Angeles–New York result (the full response also contains resolved endpoints, waypoint details, assumptions, comparison diagnostics and GeoJSON):

```json
{
  "distance_miles": 2822.92,
  "base_route_miles": 2796.68,
  "detour_distance_miles": 26.24,
  "fuel_stops": 8,
  "total_gallons": 282.292,
  "total_fuel_cost_usd": 881.47,
  "cost_of_fuel_bought_en_route_usd": 710.37,
  "cost_of_starting_tank_usd": 171.10,
  "remaining_gallons": 0.0,
  "route_verification": "road_distances_to_selected_waypoints"
}
```

- `fuel_stops_detail`: purchased gallons, station price, cost, position and arrival/departure fuel.
- `route_waypoints`: all selected intermediate waypoints, including those with no purchase.
- `map`: GeoJSON FeatureCollection for the route and markers.
- `optimization`: estimated and verified costs, selected algorithm, distinct candidate paths and comparison completeness.
- `metadata`: external call count, current processing time, cache-hit flag and original phase timings.

Errors use HTTP 400 for invalid input/location or insufficient verification budget, 422 for infeasible plans and 502 for routing-provider failure. A long route is not returned successfully with unverified fuel-stop distances when the call budget is exhausted.

### Interactive map and Postman

Open [the local map](http://127.0.0.1:8888/api/route/?start=Los%20Angeles%2C%20CA&finish=New%20York%2C%20NY&view=map) after starting the server. Leaflet displays the route, endpoints, station markers and cost summary. The map uses OpenStreetMap tiles and needs browser internet access. Station coordinates are approximate by default.

Import `fuel-route.postman_collection.json` into Postman. The collection uses port 8888; change the port if necessary.

## Architecture

```text
Request validation → Response cache → Endpoint resolution
    → OSRM base route → Spatial station search
    → Fuel-state DAG + Greedy baseline
    → Deduplicated road verification → Continuous fuel purchases
    → Fuel-balance validation → JSON / Leaflet map
```

| Component | Responsibility |
|---|---|
| `planner/views.py` | DRF validation, orchestration, response caching and rendering |
| `planner/geocode.py` | Offline city/ZIP lookup and fallback geocoding |
| `planner/routing.py`, `polyline.py` | OSRM adapter, call accounting, caching and decoding |
| `planner/geo.py`, `stations.py` | Route projection, numerical geometry and station snapshots |
| `planner/dag.py`, `optimizer.py` | Station selection and continuous fuel optimization |
| `planner/service.py` | Candidate comparison, road verification and fuel simulation |
| `planner/management/commands/import_stations.py` | Atomic CSV import and data validation |
| `planner/templates/planner/map.html` | Interactive map |
| `scripts/` | Independent optimizer checks and live submission validation |

The DAG selects forward station sequences using estimated access mileage and discretized fuel states. A monotonic-stack greedy algorithm computes exact continuous purchase quantities for each fixed ordered path under the modeled assumptions. Distinct candidates are road-verified when the budget permits, then the cheaper feasible evaluated plan is returned. See [ENGINEERING_DECISIONS.md](ENGINEERING_DECISIONS.md) for recurrence, complexity, alternatives and limitations.

## Performance and external calls

The application uses compact Polyline6 geometry, simplified verification responses, HTTP connection reuse, preloaded geographic indexes, route caching (24 hours), complete-response caching (one hour) and process-local duplicate-request suppression. Public OSRM requests are sequential and rate-limited per process; bounded parallel verification is available only for a backend that permits it.

Typical external calls: **0** for a complete cache hit, **1** for an offline-resolved trip within initial fuel range, **2** for one distinct waypoint route, and **3** for two distinct route verifications. Uncached fallback geocoding also consumes the budget. Browser tile requests are separate from backend routing calls.

### Measured results — final hotfix, local Mac, 15 December 2026

| Route | Fuel cost | Stops | Calls | Cold (ms) | Cached (ms) |
|---|---:|---:|---:|---:|---:|
| Los Angeles → New York | $881.47 | 8 | 3 | 2,500.7 | 5.1 |
| Boston → New York | $71.92 | 0 | 1 | 774.3 | 2.2 |
| Dallas → Austin | $66.82 | 0 | 1 | 569.1 | 3.9 |
| Chicago → Denver | $315.92 | 2 | 3 | 2,225.2 | 4.7 |
| Seattle → Portland | $59.20 | 0 | 1 | 599.9 | 1.5 |
| Miami → Atlanta | $219.24 | 1 | 2 | 1,193.1 | 1.6 |
| San Francisco → Los Angeles | $130.32 | 0 | 1 | 767.4 | 2.3 |
| Phoenix → Dallas | $324.83 | 2 | 2 | 1,414.0 | 4.3 |
| Minneapolis → St. Louis | $189.24 | 1 | 3 | 2,206.7 | 4.5 |
| Philadelphia → Pittsburgh | $104.51 | 0 | 1 | 756.4 | 2.0 |
| **Mean** | — | — | **1.8** | **1,300.68** | **3.21** |

Seven of ten routes required at most two calls; all cached requests required zero external calls. On the cross-country benchmark, verified Greedy cost was $892.94 versus DAG $881.47 (1.28% lower); stops decreased from 16 to 8 and detour mileage from 88.66 to 26.24 (70.4% lower). End-to-end cold latency decreased from 5.369 s in V3 to 2.501 s in the final hotfix (53.4% lower). These are individual local measurements, not production percentiles or a latency SLA.

## Tests

```bash
python manage.py check
python manage.py test planner -v 2
python scripts/check_optimizer.py
```

With the server running, in another terminal:

```bash
python scripts/verify_submission.py --base-url http://127.0.0.1:8888
```

Final observed results: **31/31 Django tests passed** (0.745 s); **500/500 independent randomized continuous LP comparisons passed** (300 feasible, 200 infeasible); the DAG also passed 200 randomized exhaustive comparisons on its discretized model. **10/10 live US routes passed**, with zero failures and a successful map HTML check. Browser map rendering was visually confirmed. Live tests verify fuel balances, range, cost, selected verified candidates, API budgets, cache consistency and GeoJSON. They do not establish exact physical station locations. Public-provider availability may vary.

## Data quality and limitations

The original price CSV is unchanged. Import rejects invalid/non-US rows, excludes conflicting OPIS identities across cities/states and conservatively uses the highest supplied price for duplicate observations without timestamps. No external fuel prices are introduced.

The CSV does not supply exact station coordinates. Imported stations default to city/ZIP centroids; OSRM verifies driving distances to those coordinates, **not physical pump availability**. Optional independently resolved coordinates can be imported with:

```bash
python manage.py import_stations --coordinates /path/to/coordinates.csv
```

The coordinate CSV must contain `opis_id,latitude,longitude`. Supplied coordinates are labeled `station_supplied`, not independently authenticated by the application. Other stations remain `city_or_zip_centroid`.

The optimizer is not globally optimal over the US road network. The DAG works on a discretized estimated-distance graph; station coverage, corridor width and road snapping affect results. The public OSRM demo has no SLA. SQLite, in-memory caching and rate limiting are single-process assessment choices, not a distributed deployment design. US coordinate validation uses approximate geographical bounds.

## Configuration

| Environment variable | Purpose |
|---|---|
| `DJANGO_DEBUG` | Set `1` only for local diagnostics (default `0`) |
| `DJANGO_SECRET_KEY` | Override local-only development secret |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated allowed hosts |
| `OSRM_BASE_URL` | Routing server URL; defaults to public OSRM |
| `OSRM_PARALLEL_VERIFY` | Set `1` only for a backend permitting concurrency |
| `PRELOAD_GEOCODING` | Set `0` to disable WSGI startup preloading |

The map sends an origin-only cross-site referrer policy consistent with [OpenStreetMap tile requirements](https://operations.osmfoundation.org/policies/tiles/). Respect provider usage restrictions; do not treat public demo infrastructure as a production service.
