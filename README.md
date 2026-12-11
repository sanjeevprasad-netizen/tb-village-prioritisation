# TB village prioritisation

Scores about 200 villages in Ranchi and Khunti (Jharkhand) for TB follow-up, detects case clusters and
hotspots, and shows the results on a web map with an exportable follow-up list.
**All TB measures and case locations are synthetic.** Village names, population, locations and facilities
are intended to be real public data (see `docs/assumptions.md`).

Build status: Phases 0, 1 and 2 done. Phase 3 (ingestion) is next.

## Start
```
docker compose up --build        # database, airflow (http://localhost:8080), api (http://localhost:8000)
```
The database container creates all schemas and tables from `sql/` on first start. To rebuild from scratch:
`docker compose down -v && docker compose up --build`.

## Start without Docker (your own local Postgres)
Needs PostGIS available on the server. Copy `.env.example` to `.env`, fill in the password, then:
```
set -a; source .env; set +a; ./sql/apply_all.sh
```
Using the default `postgres` database works but mixes these schemas into it; a dedicated database
(`createdb tb_prioritisation`) is cleaner.

## Phase 1: real reference data

This step downloads real public data, so it has to run somewhere with internet access to
`overpass-api.de`. It writes the five files the pipeline ingests and stops without writing
anything if a source cannot be reached or two sources do not line up.

### 1. Install the libraries
Debian and Ubuntu refuse to install packages into the system Python (PEP 668: "externally managed
environment"), so a virtual environment is needed. The script makes one and installs everything:

```
./setup.sh
source .venv/bin/activate
```

If `python3 -m venv` is missing: `sudo apt install python3-venv python3-full`, then run it again.
Installing geopandas pulls in GDAL and takes a few minutes. Check it worked with `pytest`.

Every command below assumes the virtual environment is active. The prompt shows `(.venv)` when
it is. In a new terminal, run `source .venv/bin/activate` again.

### 2. Get the census population file (required)
Village level population is not fetched automatically: the published files sit behind a catalogue
with unstable links, and the licence has to be read by a person rather than assumed. Download the
**Census of India 2011 Primary Census Abstract for Jharkhand at village level** (`.xlsx` or `.csv`)
from censusindia.gov.in.

### 3. Get village boundary polygons (optional but preferred)
With a real boundary dataset the villages get their true shapes and `boundary_source` is
`official`. Without one, boundaries are built as Voronoi cells around OpenStreetMap village points,
clipped to block boundaries, and marked `voronoi` — an approximation, as the spec allows.

### 4. Check your files are understood before the long run
```
python -m tools.reference_data_preparation.inspect_source_file path/to/your_census_file.xlsx
```
Replace the path with the real one. For example, with the census file in a `data/reference_input/`
folder of your own:
```
python -m tools.reference_data_preparation.inspect_source_file data/reference_input/pca_jharkhand.xlsx
```
It prints which column it recognised for each field it needs, and names the file's own columns when
something is missing, so a spelling can be added to the reader.

### 5. Run it
```
python -m tools.reference_data_preparation --census-population-file data/reference_input/pca_jharkhand.xlsx
```
With real village boundaries as well:
```
python -m tools.reference_data_preparation \
    --census-population-file data/reference_input/pca_jharkhand.xlsx \
    --village-boundary-file data/reference_input/jharkhand_villages.shp
```
Overpass responses are cached under `data/reference_cache/`, so a second run is fast and gives the
same result. Add `--refresh-cache` to fetch again.

Outputs: `village_master.csv`, `village_boundaries.geojson`, `block_boundaries.geojson`,
`district_boundaries.geojson` in `data/source_drops/village_master/`, `health_facilities.csv` in
`data/source_drops/health_facilities/`, and a source and licence record in
`docs/reference_data_sources.md`.

## Tests
```
pytest
```

## Phase 2: synthetic TB data

Run after Phase 1. It reads the village files and writes 24 months of indicator and case files.
The same seed always produces the same files, down to the case identifiers.

```
python -m tools.data_generator --months 24 --seed 42 --end-month 2026-11
```

Add `--inject-bad-rows` to also write one file holding a negative value, an unknown village code
and a duplicate key, plus one file with a column missing. Phase 3 uses these to show quarantine
working; leave the flag off for a clean run.

Outputs: `data/source_drops/indicators_monthly/`, `data/source_drops/cases_monthly/`, and the
answer key `data/planted_truth/planted_clusters.csv`, which only the tests read.

Every TB measure and case location it writes is invented. Only the villages, their populations,
their boundaries and the health facilities are real.

## Later phases (not built yet)
- Pipeline: trigger DAG `tb_village_pipeline` in the Airflow UI
