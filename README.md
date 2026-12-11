# TB village prioritisation

Scores about 200 villages in Ranchi and Khunti (Jharkhand) for TB follow-up, detects case clusters and
hotspots, and shows the results on a web map with an exportable follow-up list.
**All TB measures and case locations are synthetic.** Village names, population, locations and facilities
are intended to be real public data (see `docs/assumptions.md`).

Build status: all nine phases built. Two items remain open and are listed in
`docs/results_note.md`: the staff review has not been done, and privacy controls are not
implemented.

## Start
```
docker compose up --build        # database, airflow (http://localhost:8080), api (http://localhost:8000)
```

The database container is published on host port **5433**, not 5432, so that it does not fight a
PostgreSQL already installed on the machine. Inside compose the services reach it as
`database:5432`; from the host use `psql -h localhost -p 5433 -U postgres tb_prioritisation`. Set
`DATABASE_HOST_PORT` in `.env` if 5433 is taken as well.

The compose database starts empty. Triggering `tb_village_pipeline` in Airflow fills it from the
files already in `data/source_drops/`: ingest, score, detect clusters and hotspots, publish. That
is the whole point of the pipeline, and it is the quickest way to see it work.

Airflow prints a generated admin password on first start; look for `Password for user 'admin'` in
the `airflow-1` logs, or read `airflow/standalone_admin_password.txt` inside the container.

The database container creates all schemas and tables from `sql/` **only on the first start of a
fresh volume**. If that first start is interrupted - a port clash, a Ctrl-C part way through - the
volume is left holding a data directory that was created but never populated, and every later start
prints `Skipping initialization` and carries on without the roles or the `airflow_metadata`
database. The symptoms are `role "application_reader" does not exist` from the API and
`database "airflow_metadata" does not exist` from Airflow. Clear the volume and start again:

```
docker compose down -v && docker compose up --build
```

`down -v` removes the compose database only. Any PostgreSQL installed on the machine is untouched.

### If the containers cannot read the project files

The compose services run as non-root users: `postgres` in the database container, `airflow` in the
Airflow one. Both read project files through bind mounts, so those files have to be readable by
*other*, not only by your own user. Files copied onto the machine by a tool or an archive often
arrive mode 600, which produces errors that look unrelated to permissions - `Permission denied`
while sourcing an init script, `Could not open requirements file`, or a DAG that cannot import
`tb_prioritisation`. One command fixes the whole tree:

```
chmod -R a+rX . && chmod a+x setup.sh check_phase3.sh sql/apply_all.sh docker/database/*.sh
```

`a+rX` adds read for everyone and execute only on directories and on files that were already
executable, so it will not mark data files as programs.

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

The script also installs this project itself, so `python -m tb_prioritisation...` works from any
folder. If `python3 -m venv` is missing: `sudo apt install python3-venv python3-full`, then run it
again.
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

## Phase 3: load the files into the database

Needs PostgreSQL with PostGIS. Either `docker compose up`, or your own server with the schemas
applied (`./sql/apply_all.sh`, see above).

```
set -a; source .env; set +a          # connection details
python -m tb_prioritisation.ingestion.runner
```

It finds every file in `data/source_drops`, checks it against the section 10 rules, loads what
passes into bronze and silver, and puts what fails into the `quarantine` schema. Running it twice
changes nothing: a file is identified by its name together with the checksum of its contents, so
the same file is loaded once and a corrected file with a new checksum is picked up as new work.

To see what is waiting in quarantine, or to set an item aside:
```
python -m tb_prioritisation.ingestion.quarantine list
python -m tb_prioritisation.ingestion.quarantine ignore <identifier>
```

## Phase 4: indicators and scoring

```
python -m tb_prioritisation.scoring.runner
```

Builds the twelve-month indicators for the latest loaded month, scores every village, detects
case clusters and hotspots, writes everything to `gold`, and publishes the run so the application
would read it. Add `--reporting-month YYYY-MM` to score an earlier month.

Every number that decides a score is in `config/scoring.yaml`. Change a weight there and re-run,
and the ranking changes; nothing in the scoring code needs editing. A test covers exactly that.

## Phase 6: the API

```
uvicorn tb_prioritisation.api.main:application --reload --port 8000
```

Then open <http://localhost:8000/docs> for the generated API documentation, or
<http://localhost:8000/api/summary> to see the published run.

Every data endpoint answers from the published run only, and reports which run that was, so a
reader always knows how old the picture is. Endpoints are listed in section 11 of the
specification.

The follow-up list is filtered and sorted in Python over the two hundred published rows rather
than rebuilt as SQL per request. It is fast enough by a wide margin, and the list endpoint and the
CSV export then run the same code over the same rows, so the downloaded file cannot disagree with
the screen it came from.

## Phase 7: the web map and follow-up list

The API serves the page, so starting the API is enough:

```
uvicorn tb_prioritisation.api.main:application --port 8000
```

Then open <http://localhost:8000/>. The pipeline status page is at
<http://localhost:8000/status.html>.

Plain HTML, CSS and JavaScript with Leaflet and no build step, so what runs in the browser is what
is in the repository. The map is held inside the study area, so OpenStreetMap is only ever asked
for tiles for Ranchi and Khunti.

On a phone the map and the list become two tabs, the filters collapse behind a button, and the
village details open as a bottom sheet. Check it against `docs/phone_usability_checklist.md` at
375 px wide.

## Phase 8: the pipeline

```
docker compose up --build
```

Airflow comes up at <http://localhost:8080>. Trigger `tb_village_pipeline`, or let the monthly
schedule run it. Dropping a new month's files into `data/source_drops/` and triggering the DAG
does everything: ingest, score, detect clusters and hotspots, check, and publish.

The DAG is deliberately thin. Every task opens a connection and calls a function from
`src/tb_prioritisation`, which is why each stage can also be run on its own from the command line
as the sections above describe. The DAG holds the order and the failure behaviour, nothing else.

Two parameters when triggering by hand: `load_mode` (`auto`, `full` or `incremental`) and
`reporting_month` (`YYYY-MM`, blank for the latest loaded). In `auto` the run picks full when
nothing has been published or the scoring configuration has changed, incremental when new files
are waiting, and skips when there is neither.

The quality gate sits between evaluating a run and publishing it. A run that fails an
ERROR-severity check writes everything it computed and then simply does not become the published
one, so staff keep seeing the last good map rather than no map.

### Running it without Docker

```
./run_airflow_locally.sh
```

Airflow comes up at <http://localhost:8080> the same way, reading the DAG from `dags/` and the
database from `.env`. The script builds `.venv-airflow`, kept separate from `.venv` on purpose:
Airflow pins SQLAlchemy, Flask, pendulum and a long tail of shared libraries to exact versions,
and installing it beside the analysis stack is what broke the container image. Airflow's own
bookkeeping goes to a SQLite file under `.airflow/`; the project's data still goes to PostgreSQL.

Airflow 2.10 needs Python 3.8 to 3.12. On a newer one, point the script at an older interpreter:

```
PYTHON_FOR_AIRFLOW=python3.12 ./run_airflow_locally.sh
```

Airflow is a scheduler, not a requirement. Every task calls a function that also runs from the
command line, so the whole pipeline works without it:

```
python -m tb_prioritisation.ingestion.runner    # load any new files in data/source_drops/
python -m tb_prioritisation.scoring.runner      # indicators, scores, clusters, hotspots, publish
uvicorn tb_prioritisation.api.main:application --port 8000
```

## Phase 9: how much each weight matters

```
python -m tb_prioritisation.evaluation.weight_sensitivity
```

Raises and lowers each weight by 20% in turn, everything else held still, and reports how far the
ranking moved. It prints a table and writes it into `docs/results_note.md`. Read it before arguing
about a weight: where moving one by a fifth leaves the top twenty unchanged, the argument will not
change who gets visited.

## Where to look

- `docs/results_note.md` — what this does, what was verified, what was found, what is still open
- `docs/assumptions.md` — every interpretation made against the specification, and why
- `docs/phone_usability_checklist.md` — the manual check at 375 px
