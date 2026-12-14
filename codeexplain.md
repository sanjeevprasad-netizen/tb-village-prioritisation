# Codebase Explanation (`codeexplain.md`)

This document explains **what every file in the repository does** in detail and **how the code runs** end to end (both via Docker Compose / Airflow and standalone from the command line).

---

## 1. System Overview & Execution Flow

The **TB Village Prioritisation** system scores ~200 villages across Ranchi and Khunti districts (Jharkhand) for tuberculosis follow-up, detects spatial case clusters and local hotspots, and serves an interactive web map and exportable follow-up list.

> **Important:** Village names, Census 2011 populations, boundaries, and OpenStreetMap health facilities are real public data; all TB monthly measures and individual case locations are synthetic.

### End-to-End Architecture

```mermaid
flowchart TD
    subgraph P1["Phase 1: Reference Data Prep (tools.reference_data_preparation)"]
        OSM["Overpass API (Districts, Blocks, Villages/Hamlets, Facilities)"] --> Prep["Build Boundaries (Official or Voronoi) + Match Census 2011 + Select 200 Connected Villages"]
        Census["Census 2011 PCA (.xlsx/.csv)"] --> Prep
        Prep --> DropsRef["data/source_drops/village_master/* & health_facilities/*"]
    end

    subgraph P2["Phase 2: Synthetic Data Generator (tools.data_generator)"]
        DropsRef --> Gen["Hidden Risk -> Negative Binomial Cases + 4 Planted Clusters + Monthly Measures + Injected Problems"]
        Gen --> DropsMonthly["data/source_drops/indicators_monthly/*.csv & cases_monthly/*.csv"]
        Gen --> Truth["data/planted_truth/planted_clusters.csv (tests only)"]
    end

    subgraph P3["Phase 3–8: Monthly Pipeline (Airflow DAG or CLI Runners)"]
        DropsRef & DropsMonthly --> Mode["1. choose_load_mode (auto / full / incremental)"]
        Mode --> Extract["2. extract_new_files -> bronze.* + operations.file_load_log"]
        Extract --> Validate["3. validate_and_quarantine -> quarantine.rejected_file / rejected_record"]
        Validate --> Silver["4. load_silver -> silver.* + operations.row_warning"]
        Silver --> Ind["5. build_indicators (12-mo window + Empirical Bayes smoothing) -> silver.village_indicator_value"]
        Ind --> Score["6. score_villages (0-100 score, bands, ranks, explanations) -> gold.village_risk_score*"]
        Score --> Spatial["7. detect_clusters_and_hotspots (HDBSCAN cut + Getis-Ord Gi* + BH FDR) -> gold.case_cluster_* & village_hotspot"]
        Spatial --> Eval["8. evaluate_run (ERROR/WARNING checks + metrics) -> operations.*"]
        Eval --> Gate{"9. quality_gate (Any ERROR failed?)"}
        Gate -- "No" --> Pub["10. publish_run -> gold.current_published_run"]
        Gate -- "Yes (keep last good run)" --> Rec["11. record_run (PUBLISHED or FAILED)"]
        Pub --> Rec
    end

    subgraph P6["Phase 6–7: API & Web UI (FastAPI + Leaflet)"]
        Pub --> API["uvicorn tb_prioritisation.api.main:application (:8000)"]
        API --> Web["web/index.html (Map + Follow-up List + CSV Export) & web/status.html"]
    end
```

### Core Design Principle
All domain logic in `src/tb_prioritisation/` is written as **pure functions** operating on `pandas` / `geopandas` DataFrames or accepting a `psycopg` database connection. Neither Airflow nor FastAPI leaks into the calculation modules. As a result:
- Every stage can be run from the command line without Airflow.
- All scoring, smoothing, validation, clustering, hotspot, and API filtering logic is unit-tested without requiring a live PostgreSQL server or Airflow instance.

---

## 2. How to Run the Code

There are **two main ways** to run the system: via **Docker Compose** (easiest full stack) or **locally in Python virtual environments** against a local PostgreSQL/PostGIS instance.

### Option A: Run Everything with Docker Compose (Recommended for Quick Start)

Docker Compose starts three containers defined in `docker-compose.yml`:
1. **`database`** (`postgis/postgis:16-3.4`) — published on host port **5433** (`DATABASE_HOST_PORT:-5433` mapped to container `5432`) so it does not conflict with a host PostgreSQL on 5432.
2. **`airflow`** (`docker/airflow.Dockerfile`) — Airflow 2.10.5 (`LocalExecutor`, metadata in `airflow_metadata` DB) on **http://localhost:8080**.
3. **`api`** (`docker/api.Dockerfile`) — FastAPI + Uvicorn serving the API and `web/` static files on **http://localhost:8000**.

**Steps:**
1. Ensure project files are world-readable by non-root container users (`postgres` and `airflow`):
   ```bash
   chmod -R a+rX . && chmod a+x setup.sh check_phase3.sh sql/apply_all.sh docker/database/*.sh
   ```
2. Build and start all services:
   ```bash
   docker compose up --build
   ```
3. Find the generated Airflow `admin` password in the `airflow` container logs (`Password for user 'admin'`) or inside the container at `airflow/standalone_admin_password.txt`.
4. Open Airflow at **http://localhost:8080** and trigger the **`tb_village_pipeline`** DAG (optionally passing `load_mode`: `auto` | `full` | `incremental` and `reporting_month`: `YYYY-MM` or blank for latest).
   - It ingests the files already present in `data/source_drops/`, builds indicators, scores villages, detects clusters & hotspots, runs data quality checks, and atomically publishes the run.
5. Open the web map at **http://localhost:8000/** and the pipeline status page at **http://localhost:8000/status.html**. Interactive API docs are at **http://localhost:8000/docs**.

> **Database Initialization Caveat:** `docker-entrypoint-initdb.d/` scripts (`00_create_airflow_database.sh` and `sql/01..09`) run **only on the first start of a fresh Docker volume**. If the first startup is interrupted mid-way, wipe the volume and restart:
> ```bash
> docker compose down -v && docker compose up --build
> ```

---

### Option B: Run Locally Without Docker (Local PostgreSQL + Python `.venv`)

**Prerequisites:** PostgreSQL with the **PostGIS** extension installed.

1. **Create the virtual environment and install dependencies:**
   ```bash
   ./setup.sh
   source .venv/bin/activate
   ```
2. **Configure database connection:**
   Copy `.env.example` to `.env`, set `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE` (create a dedicated DB e.g. `createdb tb_prioritisation`), then apply all SQL schemas and roles:
   ```bash
   set -a; source .env; set +a
   ./sql/apply_all.sh
   ```
3. **Run individual pipeline phases from the CLI:**

   - **Phase 1 — Prepare Real Reference Data (optional if `data/source_drops/` already has files; requires internet access to `overpass-api.de` and Census 2011 PCA files):**
     ```bash
     # Optional: verify your Census .xlsx/.csv or boundary shapefile columns first
     python -m tools.reference_data_preparation.inspect_source_file data/reference_input/*.xlsx

     # Build village_master.csv, GeoJSON boundaries, and health_facilities.csv
     python -m tools.reference_data_preparation \
         --census-population-file data/reference_input/*.xlsx \
         --drop-unmatched-villages
     # Add --village-boundary-file <path> to use official polygons instead of Voronoi cells
     # Add --refresh-cache to bypass data/reference_cache/
     ```

   - **Phase 2 — Generate Synthetic TB Data (optional if already generated):**
     ```bash
     python -m tools.data_generator --months 24 --seed 42 --end-month 2026-11
     # Add --inject-bad-rows to also generate deliberately invalid rows & a missing-column file
     ```

   - **Phase 3 — Ingest Files into Bronze, Quarantine, and Silver:**
     ```bash
     python -m tb_prioritisation.ingestion.runner
     ```
     Manage quarantined items:
     ```bash
     python -m tb_prioritisation.ingestion.quarantine list
     python -m tb_prioritisation.ingestion.quarantine ignore <identifier>
     ```

   - **Phase 4 & 5 — Compute Indicators, Risk Scores, Clusters, Hotspots, and Publish:**
     ```bash
     python -m tb_prioritisation.scoring.runner
     # Or target a specific month:
     python -m tb_prioritisation.scoring.runner --reporting-month 2026-11
     ```

   - **Phase 6 & 7 — Start the FastAPI Backend & Web Frontend:**
     ```bash
     uvicorn tb_prioritisation.api.main:application --reload --port 8000
     ```
     Visit **http://localhost:8000/** (map), **http://localhost:8000/status.html** (status), or **http://localhost:8000/docs** (Swagger UI).

   - **Phase 9 — Run Weight Sensitivity Analysis:**
     ```bash
     python -m tb_prioritisation.evaluation.weight_sensitivity
     ```
     Computes how ±20% changes to each indicator weight affect overall Spearman rank correlation and Top-20 overlap, and updates the generated table inside `docs/results_note.md`.

   - **Optional Local Airflow (without Docker):**
     ```bash
     ./run_airflow_locally.sh
     ```
     Creates a separate `.venv-airflow` (because Airflow 2.10.5 pins older SQLAlchemy/Flask/pendulum versions incompatible with `.venv`), stores Airflow metadata in `.airflow/` (SQLite), and launches `airflow standalone` on port `8080` pointing tasks at PostgreSQL from `.env`.

### Running Tests & Acceptance Scripts
- **Run the automated test suite:**
  ```bash
  source .venv/bin/activate
  pytest
  ```
- **Run the Phase 3 end-to-end ingestion/quarantine acceptance check** (resets loaded DB facts, regenerates synthetic data with `--inject-bad-rows`, runs ingestion twice to verify idempotency, and queries DB counts):
  ```bash
  bash check_phase3.sh
  ```

---

## 3. Detailed File-by-File Explanation

### 3.1 Root Configuration & Scripts

| File | What it does |
|---|---|
| `README.md` | Quick-start guide covering Docker Compose setup, file permission troubleshooting, local PostgreSQL setup, and CLI instructions for Phases 1–9. |
| `pyproject.toml` | Standard `setuptools` package metadata defining `tb-village-prioritisation` (Python `>=3.11`) with package discovery rooted in `src/`. Installing via `pip install -e .` makes `tb_prioritisation` importable anywhere. |
| `pytest.ini` | Configures `pytest` to discover tests under `tests/`, add `.` and `src` to `pythonpath`, and suppress `DeprecationWarning` noise. |
| `requirements.txt` | Python dependencies for analysis, geospatial (`geopandas`, `shapely`, `pyproj`, `libpysal`, `esda`, `scikit-learn`), DB (`psycopg[binary]`), API (`fastapi`, `uvicorn[standard]`, `pydantic>=2`), and testing (`pytest`, `hypothesis`, `pytest-benchmark`, `httpx`). Explicitly omits `SQLAlchemy` to avoid breaking Airflow 2.10 inside the shared Airflow container. |
| `.env.example` | Template for local PostgreSQL connection variables (`PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`) and `DATABASE_HOST_PORT` (default `5433`) for Docker Compose. |
| `.gitignore` | Excludes `.env`, virtual environments (`.venv`, `.venv-airflow`), `.airflow/`, caches, and generated CSV/GeoJSON files under `data/source_drops/`, `data/planted_truth/`, and `data/reference_cache/`. |
| `setup.sh` | Bootstraps `.venv` using `python3 -m venv`, upgrades `pip`, installs `requirements.txt`, and performs an editable install (`pip install -e .`). |
| `run_airflow_locally.sh` | Creates and caches `.venv-airflow` with `apache-airflow==2.10.5` (enforcing Python 3.8–3.12 and Airflow's constraint file alongside `requirements.txt`), sets `AIRFLOW_HOME=.airflow`, `AIRFLOW__CORE__DAGS_FOLDER=dags`, loads `.env`, and executes `airflow standalone`. |
| `check_phase3.sh` | End-to-end verification script for Phase 3: applies `sql/09_row_warnings.sql`, truncates loaded data via `sql/reset_loaded_data.sql`, generates synthetic data with `--inject-bad-rows`, runs `ingestion.runner` twice to verify checksum idempotency, and prints SQL summary tables for silver, file load log, quarantine, and row warnings. |

---

### 3.2 Configuration Files (`config/`)

| File | What it does |
|---|---|
| `config/pipeline.yaml` | Operational settings: `source_drop_folder` (`data/source_drops`), `quarantine_folder` (`data/quarantine`, legacy reference; rejected files are stored in PostgreSQL), `rejected_row_circuit_breaker_fraction` (`0.10` — files with >10% bad rows are quarantined whole), `rank_stability_warning_spearman` (`0.85`), and OpenStreetMap `map.tile_url` / `tile_attribution`. |
| `config/scoring.yaml` | Single source of truth for all scoring math: defines the 6 indicators (`TB_CONFIRMED_RATE` weight 30, `TB_SCREENING_COVERAGE` weight 20 with `zero_risk_at: 25 > full_risk_at: 5` because higher is better, `TB_PRESUMPTIVE_RATE` 15, `TB_CONTACT_EXPOSURE` 15, `ASHA_POPULATION_LOAD` 10, `FACILITY_DISTANCE_KM` 10), smoothing priors (`rate_prior_strength_thousand_people: 1.0`, `proportion_prior_strength_people: 20`), 12-month aggregation (`window_months: 12`, `minimum_months_with_data: 9`), risk band thresholds (`LOW: 0`, `MODERATE: 30`, `HIGH: 55`, `CRITICAL: 75`), `minimum_coverage: 0.60`, and `explanation_levels` (`very_high: 0.75`, `high: 0.50`, `moderate: 0.25`). |
| `config/spatial.yaml` | Configures spatial analysis: UTM Zone 45N projected CRS (`projected_coordinate_system: 32645`), `case_window_months: 12`, HDBSCAN parameters (`min_cluster_size: 8`, `min_samples: 4`, `flat_clustering: dbscan_at_cut`, `cut_distance_metres: 900`), and Getis-Ord Gi\* parameters (`neighbour_count: 6`, `permutations: 999`, `false_discovery_rate: 0.05`, `random_seed: 42`). |

---

### 3.3 Docker Infrastructure (`docker-compose.yml` & `docker/`)

| File | What it does |
|---|---|
| `docker-compose.yml` | Defines the `database`, `airflow`, and `api` services, bind-mounts the repo to `/opt/project`, passes separate DB credentials (`pipeline_writer` for Airflow, `application_reader` for API), and configures health checks so Airflow and API wait until PostGIS is ready. |
| `docker/airflow.Dockerfile` | Extends `apache/airflow:2.10.5-python3.11`, copies `requirements.txt` as user `airflow`, installs `requirements.txt` together with `"apache-airflow==2.10.5"` so pip preserves Airflow's dependency pins, and launches `airflow db migrate && airflow standalone`. |
| `docker/api.Dockerfile` | Lightweight `python:3.11-slim` image installing `requirements.txt` and running `uvicorn tb_prioritisation.api.main:application --host 0.0.0.0 --port 8000`. |
| `docker/database/00_create_airflow_database.sh` | Postgres init script running before SQL files on fresh volume creation to create the `airflow_metadata` database. |
| `docker/database/run_sql_files.sh` | Postgres init script executing only `sql/[0-9][0-9]_*.sql` in order (deliberately skipping `reset_loaded_data.sql`). |

---

### 3.4 Database Schema & SQL Scripts (`sql/`)

| File | What it does |
|---|---|
| `sql/01_schemas.sql` | Enables the `postgis` extension and creates the five schemas: `bronze`, `silver`, `gold`, `quarantine`, and `operations`. |
| `sql/02_bronze.sql` | Raw ingestion tables where every column from source CSVs is stored verbatim as `text` alongside `file_load_identifier`, `source_file_name`, `source_row_number`, and `received_at`: `bronze.village_master_file_row`, `bronze.health_facility_file_row`, `bronze.village_measure_monthly_file_row`, and `bronze.tuberculosis_case_file_row`. |
| `sql/03_silver.sql` | Cleaned, typed, spatially indexed (`GiST`) tables: `silver.district`, `silver.block`, `silver.village` (with `centre_point`, `boundary_polygon`, `boundary_source`), `silver.health_facility`, `silver.village_measure_monthly` (composite PK `(village_identifier, measure_code, reporting_month)`), `silver.tuberculosis_case` (UUID PK), and `silver.village_indicator_value` (raw + block reference + smoothed values). |
| `sql/04_gold.sql` | Run-keyed analytics tables preserving full history: `gold.village_risk_score`, `gold.village_risk_score_factor_detail`, `gold.village_hotspot`, `gold.case_cluster_summary`, `gold.case_cluster_village`, and the single-row atomic pointer `gold.current_published_run` (`single_row_lock = 1`). |
| `sql/05_quarantine.sql` | Holds `quarantine.rejected_file` (stores rejected file metadata and raw `bytea` `file_content`, plus `OPEN`/`FIXED`/`IGNORED` status) and `quarantine.rejected_record` (stores row-level rejections with `natural_key`, `original_row` JSONB, `failed_rule_name`, `failure_detail`, and resolution tracking). |
| `sql/06_operations.sql` | Operational metadata tables: `operations.configuration_version` (YAML snapshots + SHA-256 hashes), `operations.file_load_log` (idempotency tracking via unique `(source_name, source_file_name, file_checksum)`), `operations.load_watermark`, `operations.pipeline_run`, `operations.data_quality_check_result`, `operations.evaluation_metric`, and `operations.task_duration`. Also adds foreign keys from all `gold.*` tables to `operations.pipeline_run`. |
| `sql/07_views.sql` | Creates `gold.village_followup_list`, joining `gold.current_published_run` -> `gold.village_risk_score` -> `silver.village`/`block`/`district` -> `gold.village_hotspot` -> `gold.case_cluster_village` so the API reads a single pre-joined view of the currently published run. |
| `sql/08_roles.sql` | Creates `application_reader` (read-only on `gold`, `operations`, `quarantine`, and `silver.district/block/village`) and `pipeline_writer` (full DML/truncate privileges across all five schemas). |
| `sql/09_row_warnings.sql` | Creates `operations.row_warning` (for section 10.3 soft warnings where rows still load) and grants permissions to `application_reader` and `pipeline_writer`. |
| `sql/apply_all.sh` | Shell helper that runs `0*.sql` sequentially using `psql -v ON_ERROR_STOP=1` against the database configured in environment variables (`PG*`). |
| `sql/reset_loaded_data.sql` | Development convenience script that truncates bronze, monthly silver facts, indicators, quarantine, warnings, file load log, and watermarks while preserving `silver.district`, `silver.block`, and `silver.village`. |

---

### 3.5 Airflow Orchestration (`dags/`)

| File | What it does |
|---|---|
| `dags/tb_village_pipeline.py` | Defines the `@monthly` Airflow DAG `tb_village_pipeline` (`max_active_runs=1`, `catchup=False`, 2 retries with 2-minute delay, compatible with both Airflow 2 and Airflow 3 imports). Accepts params `load_mode` (`auto`/`full`/`incremental`) and `reporting_month` (`YYYY-MM`). Wires 11 thin tasks in linear order:<br>1. `choose_load_mode` — calls `decide_load_mode()`; skips cleanly via `AirflowSkipException` (recording a `SKIPPED` run) if nothing is new and config is unchanged, otherwise calls `begin_run()`.<br>2. `extract_new_files` — writes unrecognized/new files to `bronze.*` or `quarantine.rejected_file`.<br>3. `validate_and_quarantine` — runs section 10 rules and circuit breaker on bronze rows.<br>4. `load_silver` — promotes valid rows (truncating and rebuilding silver facts from bronze if `load_mode == "full"`).<br>5. `build_indicators` — runs 12-month aggregation and Empirical Bayes smoothing.<br>6. `score_villages` — reads indicator rows back via `_read_indicator_frame()`, computes scores/bands/ranks/explanations, writes to `gold`.<br>7. `detect_clusters_and_hotspots` — runs HDBSCAN & Getis-Ord Gi\* and writes to `gold`.<br>8. `evaluate_run` — runs ERROR/WARNING data quality checks and collects evaluation metrics.<br>9. `quality_gate` — raises `AirflowFailException` if any `ERROR` check failed (leaving the previous published run live).<br>10. `publish_run_task` — atomically updates `gold.current_published_run`.<br>11. `record_run` — uses `TriggerRule.ALL_DONE` to always finalize `operations.pipeline_run` as `PUBLISHED` or `FAILED` and log `whole_run` duration. |

---

### 3.6 Core Python Package (`src/tb_prioritisation/`)

#### Top-Level Control & Database
| File | What it does |
|---|---|
| `src/tb_prioritisation/__init__.py` | Package marker. |
| `src/tb_prioritisation/configuration.py` | Loads and parses `config/scoring.yaml` into `ScoringConfiguration` and `IndicatorDefinition` dataclasses. Implements `risk_fraction()` (handling both higher-is-worse and higher-is-better indicators via `zero_risk_at > full_risk_at`), `band_for_score()`, and SHA-256 `configuration_hash` for change detection. |
| `src/tb_prioritisation/database.py` | Builds PostgreSQL connection URLs from `TB_DATABASE_URL` or `PGHOST`/`PGPORT`/`PGUSER`/`PGPASSWORD`/`PGDATABASE`, provides the `open_connection()` context manager (`psycopg`), and exposes `fetch_all_rows` / `fetch_one_value`. |
| `src/tb_prioritisation/pipeline_control.py` | Implements `decide_load_mode()`, `begin_run()`, and `record_skipped_run()`. In `auto` mode, selects `FULL` if no run is published yet or if `scoring.yaml` hash differs from the currently published run; `INCREMENTAL` if un-loaded files exist in `data/source_drops/`; or `SKIPPED` otherwise. |
| `src/tb_prioritisation/pipeline_run.py` | Manages run lifecycle in PostgreSQL: `code_version()` (git commit SHA), `store_configuration_version()`, `start_run()`, `finish_run()`, `publish_run()` (single-row upsert on `gold.current_published_run`), `current_published_run()`, `latest_reporting_month_available()`, and `record_task_duration()`. |

#### Ingestion (`src/tb_prioritisation/ingestion/`)
| File | What it does |
|---|---|
| `ingestion/__init__.py` | Package marker. |
| `ingestion/file_discovery.py` | Scans `data/source_drops/{village_master,health_facilities,indicators_monthly,cases_monthly}` against regex patterns (`FILE_NAME_PATTERNS`), computes SHA-256 checksums (`compute_checksum()`), parses `reporting_month` from monthly filenames, flags unrecognized filenames, and filters out `(source_name, file_name, checksum)` tuples already logged in `operations.file_load_log`. |
| `ingestion/validation.py` | Pure-function validation engine implementing section 10 rules: `check_required_columns()`, `apply_circuit_breaker()` (rejects whole file if rejected fraction exceeds `0.10`), `validate_measure_rows()` (checks known village, known measure code, valid 1st-of-month non-future `reporting_month`, non-negative `measure_value` while allowing blanks as missing, valid non-future `as_of_date`, and rejects *all* copies of intra-file duplicate keys), `validate_case_rows()` (checks ID, duplicates, numeric lat/lon, non-future date, and spatial containment via injected `village_locator`), `validate_village_rows()` (positive population), and `find_measure_warnings()` (soft warnings: screened > population, contacts > screened, confirmed cases != case file rows, value > 5× 12-month average). |
| `ingestion/loading.py` | Database DML for bronze and silver: `start_file_load()` / `finish_file_load()` / `already_loaded_files()` / `update_watermark()`, `load_rows_into_bronze()` (deletes prior rows for the same `file_load_identifier` then bulk-inserts text rows), `load_district_boundaries()` / `load_block_boundaries()` / `load_villages()` (builds valid `MultiPolygon` geometries via PostGIS `ST_MakeValid`), `load_health_facilities()`, `upsert_measures()`, and `upsert_cases()` (assigns `village_identifier` server-side via PostGIS `ST_Contains`). |
| `ingestion/quarantine.py` | Records file-level rejections (`record_rejected_file` storing raw file bytes), row-level rejections (`record_rejected_rows`), and soft warnings (`record_row_warnings`); auto-resolves open rejections as `FIXED` via `mark_rejections_fixed()` when corrected data loads; and provides a CLI (`python -m tb_prioritisation.ingestion.quarantine list | ignore <id>`). |
| `ingestion/reference_data.py` | Reads `silver.village` polygons into `StudyAreaReference` and builds an in-memory Shapely `STRtree` spatial index (`make_village_locator()`) for fast point-in-polygon validation of case rows without per-row DB round trips. Also loads 12-month historical measure averages and monthly case counts for warning checks. |
| `ingestion/pipeline_tasks.py` | Orchestrates the 3 ingestion stages shared by both the Airflow DAG and the CLI runner: `extract_new_files()`, `validate_and_quarantine()`, `load_silver()`, plus `truncate_silver_facts()` and `reload_silver_from_bronze()` for full reloads. |
| `ingestion/runner.py` | Standalone CLI entry point (`python -m tb_prioritisation.ingestion.runner`) that runs extract -> validate -> load_silver on one DB connection and prints a `StageReport` summary. |

#### Indicators & Smoothing (`src/tb_prioritisation/indicators/`)
| File | What it does |
|---|---|
| `indicators/__init__.py` | Package marker. |
| `indicators/calculation.py` | Defines `INDICATOR_RECIPES` for all 6 indicators and `build_indicator_values()`. Over a 12-month rolling window ending at `reporting_month`, requires at least `minimum_months_with_data` (9) months where **every** measure needed by an indicator is non-null. Annualizes 9–11 month numerators by `12 / months_with_data` *only* when the denominator does not also shrink with the window (so `TB_CONTACT_EXPOSURE` is not distorted). Handles `ASHA_POPULATION_LOAD` (latest non-null ASHA count) and `FACILITY_DISTANCE_KM` (nearest facility distance). |
| `indicators/smoothing.py` | Implements Empirical Bayes smoothing (`block_reference_values()`, `smooth_rate()`, `smooth_proportion()`, `add_smoothed_values()`). Pulls noisy small-village rates/proportions toward their block's aggregate rate/proportion using configured prior strengths (`1.0` thousand people for rates; `20` people for contacts). Leaves `smooth: none` indicators unchanged. |

#### Scoring & Explanations (`src/tb_prioritisation/scoring/`)
| File | What it does |
|---|---|
| `scoring/__init__.py` | Package marker. |
| `scoring/risk_score.py` | Pure scoring engine (`score_one_village()`, `score_all_villages()`). Maps each present indicator's smoothed value to a `[0, 1]` risk fraction via `config/scoring.yaml` bounds, computes coverage-weighted score (`100 * sum(weight * fraction) / sum(present_weights)`), checks staleness (`(month_end - latest_as_of_date).days > max_age_days`), assigns `INSUFFICIENT_DATA` if `coverage < 0.60` (leaving it unranked), and ranks rankable villages overall and within district with deterministic tie-breaking (`-risk_score, -coverage, -population, village_code`). |
| `scoring/explanation.py` | Generates plain-language explanations (`build_explanation()`, `level_word_for()`) from the exact `FactorDetail` rows used for scoring. Lists up to 3 top contributing factors using qualitative level words (and mirrored wording like `"very low"` for screening coverage), appends missing-indicator counts, staleness notices, or insufficient-data warnings, and intentionally **never mentions points or weights**. |
| `scoring/runner.py` | Database runner and CLI (`python -m tb_prioritisation.scoring.runner`). Queries villages + nearest facility distances via PostGIS `LATERAL` KNN (`<->` on geography), loads 12 months of measures, writes `silver.village_indicator_value`, scores villages, writes `gold.village_risk_score` and `gold.village_risk_score_factor_detail`, triggers `run_clusters_and_hotspots()`, logs task durations, and publishes the run. |

#### Spatial Analysis (`src/tb_prioritisation/spatial/`)
| File | What it does |
|---|---|
| `spatial/__init__.py` | Package marker. |
| `spatial/configuration.py` | Loads `config/spatial.yaml` into `SpatialConfiguration`, `ClusteringConfiguration`, and `HotspotConfiguration` dataclasses. |
| `spatial/clustering.py` | Implements `cases_in_window()` and `detect_case_clusters()`. Projects case points from EPSG:4326 to EPSG:32645 (metres), fits `sklearn.cluster.HDBSCAN`, and extracts flat clusters using `dbscan_clustering(cut_distance=900m, min_cluster_size=8)` (or `tree_selection` if configured) so tight transmission groups are detected rather than populous-village regional blobs. Summarizes each cluster's centroid, case count, village counts, and date span. |
| `spatial/hotspots.py` | Implements `detect_hotspots()` using Getis-Ord Gi\* (`esda.getisord.G_Local`). Computes study-area-wide Empirical Bayes smoothed case rates per village, builds a `k=6` nearest-neighbour spatial weight matrix (`libpysal.weights.KNN`) with explicit self-weight (`fill_diagonal(weights, 1.0)`) and row standardization (`"R"`), runs 999 two-sided permutations, adjusts p-values via Benjamini-Hochberg FDR (`benjamini_hochberg_adjusted_p_values()`), and classifies villages into `HOT_99`/`95`/`90`, `COLD_99`/`95`/`90`, or `NOT_SIGNIFICANT`. |
| `spatial/runner.py` | Reads cases and village centres from PostGIS, runs clustering and whole-study-area hotspot detection via `run_clusters_and_hotspots()`, and writes results to `gold.case_cluster_summary`, `gold.case_cluster_village`, and `gold.village_hotspot`. |

#### Evaluation & Quality Gates (`src/tb_prioritisation/evaluation/`)
| File | What it does |
|---|---|
| `evaluation/__init__.py` | Package marker. |
| `evaluation/checks.py` | Runs 8 automated data quality checks (`run_data_quality_checks()`) and stores results in `operations.data_quality_check_result`:<br>- **ERROR checks** (block publication): `every_village_has_exactly_one_score`, `scores_in_range_and_bands_valid`, `no_case_outside_the_selected_villages`, `insufficient_data_villages_within_limit` (<= 20%).<br>- **WARNING checks** (logged, allow publication): `no_file_rejected_in_this_run`, `stale_villages_within_limit` (<= 25%), `monthly_row_count_steady` (<= 30% MoM change), `rank_stability` (Spearman correlation >= 0.85 against last published run on the same config version). |
| `evaluation/metrics.py` | Collects non-gating summary metrics (`collect_run_metrics()`, `store_metrics()`) into `operations.evaluation_metric`: score mean/10th/90th percentiles, village counts per risk band, stale/insufficient/hotspot/cluster counts, open quarantine counts, and MoM comparison metrics (rank correlation, Top-20 overlap, band changes vs previous published run). |
| `evaluation/weight_sensitivity.py` | Standalone CLI (`python -m tb_prioritisation.evaluation.weight_sensitivity`) that raises and lowers each indicator weight by 20% while holding everything else constant, computes Spearman rank correlation and Top-20 overlap against the baseline, formats a Markdown table, and injects it between the generated markers in `docs/results_note.md`. |

#### Web API (`src/tb_prioritisation/api/`)
| File | What it does |
|---|---|
| `api/__init__.py` | Package marker. |
| `api/main.py` | FastAPI application (`application`) with GZip compression (`minimum_size=1000`) and static file serving of `web/` at `/`. Exposes 10 endpoints (all data endpoints fail with HTTP 503 if no run is published and include `pipeline_run_identifier`, `reporting_month`, `published_at`):<br>- `GET /api/summary` — run metadata, band/hotspot/stale counts, districts/blocks, map bounding box, tile URL.<br>- `GET /api/villages` — filtered and sorted follow-up list.<br>- `GET /api/villages/{village_identifier}` — detailed factor breakdown, explanation, and cluster membership.<br>- `GET /api/map/villages` — simplified GeoJSON polygons (`FeatureCollection`) colored/outlined by band & hotspot.<br>- `GET /api/map/boundaries` — district and block boundary GeoJSON.<br>- `GET /api/map/clusters` — cluster centroid points and metadata.<br>- `GET /api/followup-list.csv` — CSV download sharing the exact filter/sort logic of `/api/villages`.<br>- `GET /api/configuration` — live indicator weights, ranges, and band bounds.<br>- `GET /api/operations/runs` — recent 20 pipeline runs and open quarantine counts.<br>- `GET /healthz` — DB-free liveness check. |
| `api/repository.py` | Defines the `Repository` protocol (allowing an in-memory mock in tests) and `DatabaseRepository` querying `gold.village_followup_list`, `gold.village_risk_score_factor_detail`, `gold.case_cluster_*`, `silver.district/block/village` (with `ST_SimplifyPreserveTopology` at `0.0001`° tolerance), `operations.pipeline_run`, and `quarantine.*`. |
| `api/follow_up_list.py` | Shared Python filtering, sorting, and CSV serialization (`VillageFilters`, `apply_filters()`, `build_csv()`). Whitelists `SORTABLE_FIELDS` (raising `ValueError` -> HTTP 400 on unknown fields) and pins unranked `INSUFFICIENT_DATA` villages to the bottom in both ascending and descending sort directions. |

---

### 3.7 Web Frontend (`web/`)

| File | What it does |
|---|---|
| `web/index.html` | Main single-page UI: synthetic data banner, collapsible filter bar (district, block, risk band checkboxes, minimum score slider, stale/hotspot/needs-data toggles, search box, reset, CSV export), clickable band summary strip, mobile Map/List tabs, Leaflet map container + legend, ranked village list, and slide-over/bottom-sheet detail panel. |
| `web/application.js` | Vanilla JS + Leaflet logic (no build step). Fetches `/api/summary`, locks the map inside `map_extent` (`maxBoundsViscosity: 1`, `setMinZoom`) so OpenStreetMap tiles are only fetched for Ranchi/Khunti, renders village polygons (color-blind-safe fills + dashed outlines for `INSUFFICIENT_DATA`), overlays switchable Hotspot outlines and Cluster circle markers, fetches `/api/villages` on filter change and dims excluded polygons (`dimVillagesOutsideFilter()`), renders village details, and triggers filtered CSV downloads. |
| `web/status.html` | Operational dashboard calling `/api/operations/runs` to display open quarantine counts and a table of recent pipeline runs with statuses (`PUBLISHED`, `FAILED`, `RUNNING`, `SKIPPED`), failed check counts, durations, and most recent failure message. |
| `web/style.css` | Color-blind-safe palette, responsive desktop split-pane (60% map / 40% list) and mobile layout (`@media (max-width: 767px)`) with 44px minimum touch targets, collapsible filters, Map/List tabs, bottom-sheet detail panel, and `overflow-x: hidden`. |

---

### 3.8 Tools (`tools/`)

#### Reference Data Preparation (`tools/reference_data_preparation/`)
| File | What it does |
|---|---|
| `__main__.py` | CLI (`python -m tools.reference_data_preparation`) orchestrating the 8-step Phase 1 build: fetch districts -> fetch blocks -> read Census 2011 -> build village boundaries (official file or OSM points + Voronoi) -> match Census population -> select 200 connected villages (100/district) -> fetch health facilities -> write 5 source drop files + `docs/reference_data_sources.md`. |
| `configuration.py` | Holds `StudyAreaConfiguration` (Jharkhand `IN-JH`, Ranchi & Khunti, EPSG:32645 / 4326), `PreparationConfiguration` (Overpass URL, timeouts, retries, `villages_per_district=100`, `neighbour_touch_tolerance_metres=1.0`, paths), OSM admin levels/tags, and `SourceUnavailableError`. |
| `inspect_source_file.py` | Pre-flight CLI (`python -m tools.reference_data_preparation.inspect_source_file <path>`) to check whether Census spreadsheets (flat or hierarchical DDW_PCA) or boundary shapefiles/GeoJSONs have recognizable columns before running a full Overpass fetch. |
| `overpass_client.py` | HTTP client for `overpass-api.de` with retry/backoff on `429`/`502`/`503`/`504` and deterministic SHA-256 response caching in `data/reference_cache/overpass_<hash>.json` (bypassed with `--refresh-cache`). |
| `overpass_geometry.py` | Stitches Overpass relation member `way` geometries (`outer` and `inner` rings via `linemerge`/`polygonize`/`unary_union`) into valid Shapely `MultiPolygon`s and extracts `Point`s from nodes/centers. |
| `administrative_boundaries.py` | Queries Overpass across `admin_level` 5–6 (districts) and 6–8 (blocks), filters candidate blocks by area share and district overlap, keeps the finest administrative level per district so blocks never overlap, and attaches census district/block codes. |
| `census_population.py` | Reads `.xlsx`/`.xls`/`.csv` Census 2011 Primary Census Abstract files. Supports both flat tables (matching flexible column spellings) and hierarchical Data Dissemination Wing (`DDW_PCA*`) workbooks (propagating district/subdistrict names down to `VILLAGE` rows), keeps `RURAL` rows only, filters to Ranchi/Khunti, and deduplicates across multiple district files. |
| `village_boundary_file.py` | Optional reader (`--village-boundary-file`) for real village polygon datasets (Shapefile, GeoPackage, GeoJSON), matching flexible column spellings and reprojecting to EPSG:4326. |
| `village_points.py` | Fallback OSM fetcher querying `place~"^(village|hamlet)$"` nodes/ways inside the study districts and spatially joining them to block boundaries. |
| `voronoi_boundaries.py` | Builds study-area-wide Voronoi polygons around OSM points in EPSG:32645 (`ordered=True`, extended by 50 km) and clips each cell to its block. Also implements `absorb_cells_without_census_data()` (`--drop-unmatched-villages`), merging unmatched hamlet polygons into their nearest census-matched neighbour (preferring same block) so the map stays contiguous without holes. |
| `name_normalisation.py` | Unicode NFKD ASCII folding, punctuation stripping, and uppercasing (`normalise_name()` — preserving suffixes like *Kalan*/*Khurd*) plus numeric code normalization (`normalise_official_code()` — stripping `.0` and leading zeros). |
| `matching.py` | Joins Census 2011 rows onto villages by: (1) official code, (2) `(block_name, village_name)` excluding intra-block duplicates, (3) unique study-area name. Releases weaker duplicate claims via `_keep_one_village_per_census_row()` so no population is double-counted, and optionally imputes unmatched rows from block medians (`population_is_estimated = true`). |
| `village_selection.py` | Builds a spatial neighbour graph (`build_neighbour_graph()` with `STRtree` + 1m tolerance), picks the border-crossing Ranchi–Khunti pair sharing the longest boundary (`choose_border_seed_pair()`), runs deterministic BFS (`grow_from_seed()`) to select 100 villages per district, and verifies `count_connected_components() == 1`. |
| `health_facilities.py` | Queries Overpass for `amenity` (`hospital|clinic|doctors|health_post|dispensary`) and `healthcare` nodes/ways/relations within the study bounding box (including border-adjacent facilities). |
| `writers.py` | Writes the 5 sorted files into `data/source_drops/` (`village_master.csv`, `village_boundaries.geojson`, `block_boundaries.geojson`, `district_boundaries.geojson`, `health_facilities.csv`) and updates `docs/reference_data_sources.md`. |

#### Synthetic Data Generator (`tools/data_generator/`)
| File | What it does |
|---|---|
| `__main__.py` | CLI (`python -m tools.data_generator --months N --seed S --end-month YYYY-MM [--inject-bad-rows]`) generating deterministic monthly CSVs and planted truth. |
| `configuration.py` | Dataclasses holding all generator parameters: `HiddenRiskConfiguration`, `CaseConfiguration` (`1.8` state rate, negative binomial shape `3.0`), `PlantedClusterConfiguration` (`(35, 25, 18, 10)` cases >= 8 km apart, 400–600m spread, last 6 months), `MeasureConfiguration`, `DeliberateProblemConfiguration` (5% missing, 5 insufficient-data villages, 10% stale villages), and paths. |
| `village_context.py` | Reads Phase 1 outputs, projects geometries to EPSG:32645, computes nearest facility distances, builds spatially smoothed random fields across neighbouring villages, and computes each village's latent `hidden_risk` vector. |
| `case_generation.py` | Generates monthly background cases using a negative binomial distribution driven by population and `hidden_risk` (with deterministic UUIDv5 IDs), plus 4 tight Gaussian planted clusters in the 2 largest well-separated villages per district (`generate_planted_clusters()`), converting all projected coordinates back to WGS84 lon/lat. |
| `measure_generation.py` | Generates monthly `PEOPLE_SCREENED`, `PRESUMPTIVE_CASES`, `CONFIRMED_CASES` (matching generated case counts), `SCREENED_CONTACTS`, and `ASHA_WORKER_COUNT` correlated with `hidden_risk` plus lognormal monthly noise. |
| `problem_injection.py` | Injects realistic data quality edge cases (`inject_problems()`): drops 6 recent months for 5 villages to trigger `INSUFFICIENT_DATA`, blanks 5% random values, backdates `as_of_date` by 6 months for 10% of villages to trigger staleness, and (with `--inject-bad-rows`) appends negative values, unknown village `999999999`, and duplicate keys, plus drops `as_of_date` from one file to test the quarantine pipeline. |
| `writers.py` | Clears old generated CSVs and writes `indicators_YYYY_MM.csv`, `cases_YYYY_MM.csv`, and `data/planted_truth/planted_clusters.csv`. |

---

### 3.9 Data, Documentation & Tests (`data/`, `docs/`, `tests/`)

#### `data/` and `docs/`
- `data/reference_input/`: Holds raw Census 2011 Primary Census Abstract Excel workbooks (`DDW_PCA2019_2011_MDDS with UI.xlsx`, `DDW_PCA2020_2011_MDDS with UI.xlsx`).
- `data/reference_cache/`: Cached Overpass JSON responses (`overpass_*.json`).
- `data/source_drops/`: Drop folder watched by ingestion (`village_master/`, `health_facilities/`, `indicators_monthly/`, `cases_monthly/`).
- `data/planted_truth/planted_clusters.csv`: Ground-truth cluster assignments used solely by spatial evaluation tests.
- `docs/project_explained.md`: Detailed narrative walkthrough of the entire project, design rationale, verification results, and bugs caught during development.
- `docs/assumptions.md`: Log of specification interpretations, technical decisions (e.g., HDBSCAN `dbscan_at_cut`, Python list filtering, DB-backed quarantine), and data limitations.
- `docs/results_note.md`: Summary of verified test metrics, placeholder markers for the generated weight sensitivity table, limitations, and the pending staff review checklist.
- `docs/reference_data_sources.md`: Auto-generated provenance and licence record written by Phase 1.
- `docs/phone_usability_checklist.md`: Manual 10-point mobile verification checklist at 375 px viewport width.
- `docs/TB village prioritisation - how it works.pdf`: PDF copy of the system explanation document.

#### `tests/` (Automated Test Suite)
| Test File | What it verifies |
|---|---|
| `tests/reference_data/test_census_population.py` | Flat and hierarchical `DDW_PCA` census file parsing, rural filtering, district filtering, and error reporting. |
| `tests/reference_data/test_boundary_file_path.py` | Loading real boundary shapefiles/GeoJSONs and preventing duplicate block codes across districts. |
| `tests/reference_data/test_geometry_building.py` | Stitching Overpass relation ways into polygons and building Voronoi cells. |
| `tests/reference_data/test_matching_and_names.py` | Name normalization (preserving suffixes), code normalization, duplicate-claim release, and block median estimation. |
| `tests/reference_data/test_village_selection.py` | Neighbour graph building, border seed selection, BFS growth, and single-component connectivity checks. |
| `tests/reference_data/test_end_to_end_preparation.py` | End-to-end Phase 1 run using a stubbed `OverpassClient` and synthetic census data. |
| `tests/data_generator/conftest.py` & `test_generated_files.py` | End-to-end Phase 2 verification: deterministic seeding, valid WGS84 coordinates inside village boundaries, planted cluster structure, and injected problems. |
| `tests/ingestion/test_file_discovery.py` | Filename pattern matching, unrecognized file reporting, month parsing, and checksum deduplication. |
| `tests/ingestion/test_validation_rules.py` | Every section 10 rejection rule, soft warning rule, required-column error, and 10% circuit breaker. |
| `tests/indicators/test_aggregation_and_smoothing.py` | 12-month window rules, 9-month threshold, selective annualization (contact exposure non-inflation), and exact reproduction of worked Empirical Bayes smoothing examples (`2.64` and `2.45`). |
| `tests/scoring/conftest.py`, `test_risk_score.py` & `test_explanation.py` | Hypothesis property tests (monotonicity, `[0, 100]` bounds), exact band boundaries, `0.60` coverage cutoff, staleness boundary, weight-config-only ranking changes, and plain-language explanation constraints (no "point", "weight", "score", or "contribution"). |
| `tests/spatial/conftest.py` & `test_clustering_and_hotspots.py` | Planted cluster recovery (>= 70% per cluster, Adjusted Rand Index > 0.70), Getis-Ord Gi\* z-scores, and 0% false hotspots across 50 spatially structureless null datasets. |
| `tests/evaluation/test_weight_sensitivity.py` | Weight scaling, Spearman/Top-20 comparisons, Markdown table generation, and safe marker replacement in `results_note.md`. |
| `tests/api/conftest.py` & `test_endpoints.py` | FastAPI `TestClient` tests using an in-memory `Repository`: all 10 endpoints, 503 pre-publish handling, filter/sort/search behavior, unranked-last pinning, SQL-injection-safe sort whitelist, and row-for-row parity between `/api/villages` and `/api/followup-list.csv`. |
| `tests/web/test_web_pages.py` | Contract tests linking `web/` to `api/`: ensures all called API endpoints and DOM element IDs exist, band colors match spec, map bounds lock is present, and mobile CSS rules (`44px` tap targets, bottom sheet, `overflow-x: hidden`) exist. |
| `tests/pipeline/test_pipeline_control.py` | Tests `decide_load_mode()` branches (`auto`/`full`/`incremental`/`skipped`, config change forcing full reload) and `failed_error_checks()` gating using a `StubConnection`. |
| `tests/pipeline/test_dag_structure.py` | Loads `dags/tb_village_pipeline.py` via `DagBag` (skips if Airflow isn't installed in the active venv) and verifies task count, exact order, `max_active_runs == 1`, `quality_gate` placement, and `ALL_DONE` on `record_run`. |
| `tests/performance/test_performance_targets.py` | Benchmarks 200-village scoring (< 3s), API endpoints and CSV export (< 1s), and simplified `village_boundaries.geojson` payload size (< 1 MB). |
