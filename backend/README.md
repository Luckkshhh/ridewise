# RideWise Backend

**RideWise** is an event-aware ride demand prediction and smart driver repositioning backend for **Bengaluru**. It determines which city zones face driver shortages or surpluses, scores candidate moves using upcoming/ongoing events and road network distances, and produces deterministic, capacity-safe driver repositioning recommendations over REST APIs.

The core algorithm layer (`reposition.py` and `services/distance.py`) is completely decoupled from FastAPI and from the JSON sample providers so real demand-prediction models, driver-telemetry streams, and OpenStreetMap road graphs can be plugged in later without rewriting the algorithms.

## Features

- **10 Bengaluru zones** covering M. Chinnaswamy Stadium, Bangalore International Exhibition Centre, Palace Grounds, Manyata Tech Park, Whitefield, Koramangala, Electronic City, Indiranagar, Jayanagar, and Marathahalli (approximate OpenStreetMap-derived coordinates).
- **250 simulated drivers** with unique IDs, current zone, status (`Available`, `Busy`, `Offline`, `Repositioning`), and repositioning willingness.
- **Event-aware priority scoring** combining normalized shortage magnitude/severity, event impact (category, attendance, time to start, ongoing status, proximity), and travel distance (`Ws = 0.5`, `We = 0.3`, `Wd = 0.2`, configurable).
- **Manual Dijkstra shortest-path routing** (no NetworkX) over a configurable road graph separated from the algorithm so OSM road exports can be dropped in later. Unreachable zones are never approximated with straight-line distance.
- **Deterministic greedy allocation** that assigns only available, willing drivers from surplus zones, assigns each driver at most once, never exceeds destination requirements, never drops a source below its required supply, and never mutates driver status.
- **No event double-counting**: `required_drivers` comes strictly from `predicted_demand`; event priority only orders existing shortages.
- **FastAPI REST API** with CORS enabled and interactive Swagger documentation.

> **Note on data:** Zone coordinates are approximate OpenStreetMap-derived centroids. The road graph links and edge distances in `services/distance.py` are **simulated illustrative corridor distances** (not exact real-world routing data) structured so real OSM road data can replace them later via `RoadGraph.from_dict()` or `RoadGraph.from_json_file()`.

## Tech Stack

- **Python** 3.11+
- **FastAPI** & **Uvicorn**
- **Pydantic** v2
- **PostgreSQL** + **PostGIS** (SRID 4326 geographical points)
- **SQLAlchemy** 2.0, **GeoAlchemy2**, **Psycopg** v3, **Alembic**
- **Pytest** & **HTTPX** (testing)

## Directory Structure

```text
backend/
├── .gitignore
├── .env.example                 # Database environment template (copy to .env)
├── README.md
├── alembic.ini                  # Alembic migration configuration
├── alembic/
│   ├── env.py                   # Loads DB URL dynamically from env vars
│   ├── script.py.mako
│   └── versions/
│       ├── 0001_initial_postgis_schema.py
│       └── 0002_csv_schema_compatibility.py
├── database/
│   ├── config.py                # Env-based PostgreSQL settings & URL builder
│   └── session.py               # SQLAlchemy 2.0 engine, Base, get_db(), health check
├── main.py                      # FastAPI routes & HTTP error translation only
├── reposition.py                # Pure repositioning, scoring, and greedy allocation logic
├── requirements.txt             # Python dependencies
├── data/
│   ├── zones.csv                # 18 Bengaluru zones
│   ├── events.csv               # 24 Bengaluru events
│   ├── historical_demand.csv    # 15-minute historical pickup counts
│   ├── predictions.csv          # 15-minute zone demand predictions
│   └── drivers.csv              # 250 simulated drivers (KA-D001..KA-D250)
├── models/
│   ├── db_models.py             # SQLAlchemy 2.0 + GeoAlchemy2 ORM models
│   └── schemas.py               # Pydantic request/response & DB-aligned schemas
├── services/
│   ├── distance.py              # Configurable road graph + manual Dijkstra
│   ├── data_service.py          # CSV loading & cross-file validation
│   ├── data_importer.py         # Idempotent CSV-to-PostgreSQL/PostGIS importer
│   └── db_service.py            # Reusable DB CRUD & PostGIS spatial queries
└── tests/
    ├── test_reposition.py       # Algorithm & Dijkstra unit tests
    ├── test_api.py              # Endpoint integration tests
    ├── test_database.py         # Offline DB config, ORM, schema & migration tests
    └── test_importer.py         # CSV importer & schema compatibility tests
```

## Setup & Installation

From the project root directory:

```bash
# 1. Create a virtual environment
python -m venv .venv

# 2. Activate it
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt
```

## Running the Server

```bash
uvicorn main:app --reload
```

The API will be available at `http://127.0.0.1:8000`.

### Interactive API Docs (Swagger)

Open `http://127.0.0.1:8000/docs` in your browser to explore and test every endpoint interactively. ReDoc is also available at `http://127.0.0.1:8000/redoc`.

## API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/zones` | Zone metadata, coordinates, predicted demand, available/required/max drivers, and status (`shortage`, `balanced`, `surplus`). Supports optional `?zone_id=` filter (`404` on invalid ID). |
| `GET` | `/events` | All event fields (ID, name, category, venue, zone ID, coordinates, date, start/end time, attendance, status). Supports optional `?zone_id=` and `?status=`. |
| `GET` | `/predict` | Zone-level 15-minute demand predictions, timestamp, and event influence indicator. Supports optional `?zone_id=`. |
| `GET` | `/drivers` | Driver ID, current zone, availability status, and willingness to reposition. Supports optional `?zone_id=` and `?status=`. |
| `POST` | `/reposition` | Runs the full workflow and returns recommendations, remaining shortages, and unfulfilled requirement count. Accepts an optional JSON body to plug in live external data providers or custom priority weights without altering the algorithm. Does not mutate driver statuses. |
| `GET` | `/dashboard` | Aggregated operational KPIs (zone counts, driver status counts, upcoming events, total predicted demand, total recommendations) and zone-wise supply-demand summaries. |


`GET /reposition` (moves only) and `GET /reposition/plan` (moves plus per-zone supply before and after, drivers in and out, and the reason for each unfilled shortage) both accept `?hour=`, `?scenario=` and `?max_distance_km=`.

### Example `POST /reposition` Response

```json
{
  "total_recommendations": 39,
  "recommendations": [
    {
      "driver_id": "D166",
      "from_zone": "Indiranagar",
      "to_zone": "M. Chinnaswamy Stadium",
      "reason": "High predicted demand due to upcoming cricket: RCB vs CSK T20 Showdown",
      "estimated_distance_km": 5.8,
      "priority_score": 0.6251
    }
  ],
  "remaining_shortages": [
    {
      "zone_id": "Z02",
      "zone_name": "Bangalore International Exhibition Centre",
      "missing_drivers": 4
    }
  ],
  "unfulfilled_driver_requirements": 4
}
```

## Running Tests

From the project root directory:

```bash
pytest -v
```

The test suite covers Dijkstra pathfinding (including unreachable destinations), single/multiple shortage & surplus zones, no shortage, no surplus, no available drivers, unwilling drivers, exclusion of busy/offline/repositioning drivers, upcoming event priority boost, proximity preference, destination/source capacity bounds, single assignment per driver, validation errors for invalid zone IDs and duplicate drivers, and every REST endpoint contract.

## Swapping in Real Data Later

- **Road network:** Replace `build_default_road_graph()` in `services/data_service.py` with `RoadGraph.from_json_file(path)` loaded from an OSM-derived graph JSON (`{"nodes": [...], "edges": [{"from_zone": "...", "to_zone": "...", "distance_km": ...}]}`).
- **Demand predictions & drivers:** Either swap the repository methods in `services/data_service.py` or pass live payloads directly to `POST /reposition` (or `generate_recommendations()` in `reposition.py`).

## PostgreSQL + PostGIS Database Setup

The repository includes a ready-to-use **PostgreSQL + PostGIS** schema layer (`database/`, `models/db_models.py`, `services/db_service.py`, and `alembic/`). No sample data is inserted by migrations, and the six existing endpoints preserve their current behavior until you populate the database and switch data access over.

### 1. Install PostgreSQL and PostGIS

- **Windows:** Download the official PostgreSQL installer (15 or 16+), then install the **PostGIS Bundle** via **Stack Builder** (Spatial Extensions).
- **macOS (Homebrew):**
  ```bash
  brew install postgresql@16 postgis
  brew services start postgresql@16
  ```
- **Ubuntu / Debian:**
  ```bash
  sudo apt update
  sudo apt install postgresql postgis postgresql-16-postgis-3
  ```

### 2. Create Database and User

Open `psql` as a PostgreSQL superuser (`postgres`):

```sql
CREATE USER ridewise_user WITH PASSWORD 'replace_with_strong_password';
CREATE DATABASE ridewise OWNER ridewise_user;
\c ridewise
CREATE EXTENSION IF NOT EXISTS postgis;
```

Verify PostGIS is active:

```sql
SELECT PostGIS_Version();
```

*(The initial Alembic migration also executes `CREATE EXTENSION IF NOT EXISTS postgis;`, which requires the connecting role to have permission to create extensions or for a superuser to enable it beforehand as shown above.)*

### 3. Configure Environment Variables

Copy `.env.example` to `.env` at the project root and fill in your local credentials (never commit `.env`):

```powershell
# Windows (PowerShell)
Copy-Item .env.example .env
```

```bash
# macOS / Linux
cp .env.example .env
```

Supported variables:
- `DATABASE_URL` (optional full URL; overrides individual `POSTGRES_*` values; `postgres://` and `postgresql://` are automatically normalized to `postgresql+psycopg://`)
- `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
- `DB_ECHO`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`
- `USE_DATABASE_BACKEND` (defaults to `false` so the existing JSON-backed endpoints continue working out of the box)

### 4. Run Alembic Migrations

From the project root directory:

```bash
# Apply the initial PostGIS schema (creates empty tables only — no sample data)
alembic upgrade head

# Check current revision
alembic current

# Roll back if needed
alembic downgrade base
```

### 5. Database Tables Created (SRID 4326)

| Table | Purpose | Spatial / Key Highlights |
| :--- | :--- | :--- |
| `zones` | Bengaluru operational zones | `location Geometry(POINT, 4326)` with GIST index (`idx_zones_location`) |
| `events` | Events affecting zone demand | FK `zone_id -> zones.id`, `event_datetime`, `estimated_attendance >= 0` |
| `historical_demand` | Historical ride demand time-series | FK `zone_id -> zones.id`, `timestamp`, `ride_demand >= 0` |
| `predictions` | 15-minute predicted demand | FK `zone_id -> zones.id`, `predicted_demand >= 0`, `event_influence` |
| `drivers` | Driver state records | FK `current_zone_id -> zones.id`, status check constraint, `willing_to_reposition` |
| `reposition_recommendations` | Persisted recommendation history | FKs to `drivers.id` and `zones.id` (source & destination), distance, score, reason |

### 6. Reusable Spatial & Connection Helpers

- **Connection check:** `from database.session import check_database_connection` verifies both PostgreSQL connectivity and PostGIS availability.
- **FastAPI dependency:** `from database.session import get_db` yields a SQLAlchemy `Session` with automatic rollback and cleanup (already wired for future endpoint migration in `main.py`).
- **Spatial queries (`services/db_service.py`):**
  - `build_point_geometry(longitude, latitude)` / `build_point_wkt(longitude, latitude)` (strict `(lon, lat)` order, SRID 4326)
  - `find_zones_within_radius_km(db, latitude, longitude, radius_km)`
  - `find_nearest_zones(db, latitude, longitude, limit=5)`
  - `calculate_zone_distance_km(db, from_zone_id, to_zone_id)` *(for spatial lookups/analytics only — Dijkstra road distance in `services/distance.py` remains untouched)*

