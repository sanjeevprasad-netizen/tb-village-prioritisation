# Assumptions and decisions

## Open items
1. **Real data access (Phase 1).** The build session could not reach overpass-api.de,
   nominatim.openstreetmap.org, datameet.org, census2011.co.in or geodata.ucdavis.edu: the network
   policy refused all of them. No village names have been invented. The Phase 1 tool is therefore
   written to run on a machine that does have access, and is tested against stubbed responses
   rather than the live service. **Phase 1 is not accepted until someone runs it and the real
   outputs are checked.**
2. **Quarantine storage.** The spec layout says to remove `data/quarantine/` and store rejected files in the
   database, but section 10.1 still says to move files into that folder. This build follows the layout note:
   `quarantine.rejected_file.file_content` (bytea) holds the rejected file and the `quarantine_file_path`
   column from section 7.4 is replaced by it. Needs confirming.
3. **Out of scope (per spec):** privacy suppression, DBSCAN comparison, 5,000-village load test, Hindi labels,
   MLflow, authentication.

## Interpretation points in the specification

1. **Annualising a short window (section 8.1).** The rule says to scale summed numerators by
   12 / months with data when 9 to 11 months are present. Applied literally this also scales
   TB_CONTACT_EXPOSURE, whose denominator is itself a sum over the same months, which would
   inflate the proportion by 12 / n. Scaling is therefore applied only where the denominator does
   not shrink with the window: the confirmed rate, screening coverage and presumptive rate. A
   test covers this: ten months of 5 contacts from 100 screened stays 5%, not 6%.
2. **The sample explanation sentence (section 8.4).** The sample reads "is low" for screening
   coverage of 9% and "is high" for a distance of 8.2 km. Those values are at risk fractions of
   0.80 and 0.775, and `explanation_levels.very_high` is 0.75, so the configuration produces
   "very low" and "very high". The configured thresholds are treated as the authority, because
   they are what a person can change; the sample sentence is prose. Tests assert the
   configuration's wording.
3. **Ties between equal contributions.** Where two indicators contribute the same number of
   points, the one listed first in `scoring.yaml` is named first. Configuration order is what a
   reader of that file would expect, and it keeps the output stable.
4. **Row-level warnings (section 10.3).** The specification says the row loads and the warning is
   recorded, but names no table for it. Warnings go to `operations.row_warning`.
5. **`VALUE_FAR_ABOVE_RECENT_AVERAGE` has no floor.** Implemented as written. With monthly case
   counts of 0, 1 and 2, an average of 0.4 makes any month with 3 cases "more than five times"
   the average, so this rule fires often and its count should be read with that in mind.

## Phase 5: two findings about the specified spatial methods

### HDBSCAN's own cluster selection returns regions, not clusters
Section 8.5 specifies `sklearn.cluster.HDBSCAN` with `cluster_selection_method: eom`. Run that way
on the generated data, it returns 13 clusters holding 73% of all cases, spanning 15 to 19 km each.
It recovers every planted cluster, but by swallowing it into a regional blob: the Adjusted Rand
Index against the planted truth is 0.056, against the 0.70 the acceptance test requires. No
combination of `min_cluster_size`, `min_samples`, `cluster_selection_epsilon` or `leaf` selection
reached above 0.26.

The cause is that HDBSCAN follows varying density, which is the right behaviour when clusters are
genuinely of different densities. Here the denser regions it finds are populous villages, so it
answers a question nobody asked. The specification's own reasoning for `min_cluster_size: 8`
assumes a background of about 1 case per km² per year; the real study area runs at 0.074, because
219,809 people at the state rate produce about 400 cases a year across 4,879 km².

The fix keeps the specified estimator and changes only how the flat clustering is taken out of it:
`HDBSCAN.dbscan_clustering(cut_distance)` cuts the fitted hierarchy at one density instead of
letting the tree choose. On the real study area this gives 5 clusters, all four planted clusters
recovered at 83% or better, and an index of 0.78. Controlled by `clustering.flat_clustering` in
`config/spatial.yaml`; set it to `tree_selection` to get the specified behaviour back.

The cut distance is 900 m. It is the only value tested that passes every acceptance check on both
the real study area and an independent synthetic one: 800 m scores better on the real data (index
0.84) but misses a ten-case cluster in the synthetic one, and 1,000 m does the reverse.

### A village holding a cluster is not necessarily a hotspot
Section 13.1 asks that the villages containing the two largest planted clusters be classified HOT.
That cannot be guaranteed, and the specification says why in section 8.6: Gi\* asks whether a
village *together with its neighbours* is unusually high. The largest planted cluster sits in a
village of 3,956 people whose six nearest neighbours are large, sparse and quiet; its own rate is
7.7 per 1,000 against a study-area 2.0, but the neighbourhood is ordinary and its z-score is 0.45.

Clustering and hotspot detection answer different questions, which is why both exist. The test
asserts what Gi\* can promise: such a village has a positive z-score and is never classified COLD.

Two further decisions: the self-weight is set explicitly with `fill_diagonal` before
row-standardising, rather than leaving the library to infer it; and `alternative="two-sided"` is
stated rather than inherited, because the library's default is one-sided and is changing in its
next major release. Two-sided is the convention for hotspot maps and the more conservative of the
two. The null check passes either way: across 50 datasets with no spatial structure, 0.00% of
villages were classified HOT_95 or stronger.

## Phase 6 decisions

- **The follow-up list is filtered in Python, not in SQL.** The published list is two hundred
  rows, so it is fetched once per request and filtered in memory. This is far inside the
  one-second target, and it means `/api/villages` and `/api/followup-list.csv` share one
  implementation: the exported file cannot disagree with the screen it was exported from. A
  single test asserts exactly that.
- **Sort fields are whitelisted.** A sort field that is not in the allowed list is refused with
  400 rather than passed on.
- **Map simplification tolerance is 0.0001 degrees**, about ten metres. On the real boundaries
  this takes the payload from 218 kB to 201 kB, against a limit of 1 MB; gzip then takes it
  further. Ten metres is well below what is visible at the zoom levels the map allows.

## Phase 8 decisions

- **Ingestion is three stages, not one.** Section 9 names `extract_new_files`,
  `validate_and_quarantine` and `load_silver` as separate tasks, so ingestion was restructured to
  match: every file reaches bronze exactly as received before any rule runs, validation records
  what fails against the bronze row number, and only rows nothing objected to are promoted. The
  single-command ingestion now calls these same three stages, so there is one implementation.
- **The DAG imports work on Airflow 2 and 3.** Airflow 3 moved the decorators into `airflow.sdk`
  and warns about the old paths; Airflow 2 has only the old paths. The file tries the new ones
  first and falls back, so it runs clean on either. The container pins 2.10.5, which is what the
  image provides; the DAG was loaded and its shape tested against Airflow 3.1.8, because Airflow 2
  does not support the Python version available in the build environment.
- **A skipped run still writes a `pipeline_run` row**, with status SKIPPED and the reason. A run
  that leaves no trace is indistinguishable from a run that never happened.
- **`record_run` uses the all-done trigger rule**, so a run that fails is recorded as FAILED
  rather than left saying RUNNING for ever.

## Decisions
- Airflow pinned to 2.10.5 (Python 3.11 image). Verify this is the current stable release before building.
- Database image `postgis/postgis:16-3.4`.
- Gold tables reference `operations.pipeline_run` through foreign keys added in `06_operations.sql`, since
  the numbered order puts gold before operations.
- Extra columns not in the spec: `state_name` in the village master bronze table (needed for
  `silver.district.state_name`), `file_load_identifier` and `loaded_at` on `silver.health_facility`.
- Development database passwords are in `sql/08_roles.sql` and `docker-compose.yml`.

## Data sources and licences

Filled in automatically by the Phase 1 tool, which writes `docs/reference_data_sources.md` on every
successful run. Planned sources and what still has to be checked:

| Data | Source | Licence |
|---|---|---|
| District and block boundaries | OpenStreetMap, via the Overpass API | ODbL 1.0, attribution required |
| Village and hamlet points | OpenStreetMap, via the Overpass API | ODbL 1.0, attribution required |
| Health facilities | OpenStreetMap health tags, via the Overpass API | ODbL 1.0, attribution required |
| Village population, households, scheduled tribe and caste share | Census of India 2011 Primary Census Abstract, village level, Jharkhand | **To be read and recorded by whoever downloads it.** Published by the Office of the Registrar General and Census Commissioner, India |
| Village boundary polygons (preferred) | A real village boundary dataset supplied as a file. A village boundary shapefile for Jharkhand 2011, linked to the Primary Census Abstract, is published through Stanford's geospatial collection | **To be read and recorded.** Terms vary by dataset and some are restricted to one institution |
| Village boundary polygons (fallback) | Voronoi cells around OpenStreetMap village points, clipped to block boundaries | Derived from OpenStreetMap, ODbL 1.0 |

### OpenStreetMap settlement points are not Census villages
The first real run selected 200 villages, of which 102 had no Census 2011 row. Checking those 102
names against the census showed that only 3 existed anywhere in the two districts' village lists
and none in the same block, so this is not a spelling or matching failure: those OpenStreetMap
points are hamlets, tolas and other sub-settlements that are not separate revenue villages, plus a
few block headquarters mapped as settlement points.

Two ways to deal with this, both supported:
- `--drop-unmatched-villages` keeps only villages that matched a census row, so every population
  is real. The Voronoi cells are rebuilt around the villages that remain, so they still tile their
  blocks and the study area stays connected. The cells are larger, because fewer points divide the
  same ground.
- Without the flag, unmatched villages are kept with the block median population and
  `population_is_estimated = true`, as section 5 of the specification describes.

Supplying real village boundary polygons with `--village-boundary-file` avoids the problem
altogether: such datasets carry the census village code, so matching is by code rather than name.

### Interpretation points in the specification

1. **Annualising a short window (section 8.1).** The rule says to scale summed numerators by
   12 / months with data when 9 to 11 months are present. Applied literally this also scales
   TB_CONTACT_EXPOSURE, whose denominator is itself a sum over the same months, which would
   inflate the proportion by 12 / n. Scaling is therefore applied only where the denominator does
   not shrink with the window: the confirmed rate, screening coverage and presumptive rate. A
   test covers this: ten months of 5 contacts from 100 screened stays 5%, not 6%.
2. **The sample explanation sentence (section 8.4).** The sample reads "is low" for screening
   coverage of 9% and "is high" for a distance of 8.2 km. Those values are at risk fractions of
   0.80 and 0.775, and `explanation_levels.very_high` is 0.75, so the configuration produces
   "very low" and "very high". The configured thresholds are treated as the authority, because
   they are what a person can change; the sample sentence is prose. Tests assert the
   configuration's wording.
3. **Ties between equal contributions.** Where two indicators contribute the same number of
   points, the one listed first in `scoring.yaml` is named first. Configuration order is what a
   reader of that file would expect, and it keeps the output stable.
4. **Row-level warnings (section 10.3).** The specification says the row loads and the warning is
   recorded, but names no table for it. Warnings go to `operations.row_warning`.
5. **`VALUE_FAR_ABOVE_RECENT_AVERAGE` has no floor.** Implemented as written. With monthly case
   counts of 0, 1 and 2, an average of 0.4 makes any month with 3 cases "more than five times"
   the average, so this rule fires often and its count should be read with that in mind.

## Phase 5: two findings about the specified spatial methods

### HDBSCAN's own cluster selection returns regions, not clusters
Section 8.5 specifies `sklearn.cluster.HDBSCAN` with `cluster_selection_method: eom`. Run that way
on the generated data, it returns 13 clusters holding 73% of all cases, spanning 15 to 19 km each.
It recovers every planted cluster, but by swallowing it into a regional blob: the Adjusted Rand
Index against the planted truth is 0.056, against the 0.70 the acceptance test requires. No
combination of `min_cluster_size`, `min_samples`, `cluster_selection_epsilon` or `leaf` selection
reached above 0.26.

The cause is that HDBSCAN follows varying density, which is the right behaviour when clusters are
genuinely of different densities. Here the denser regions it finds are populous villages, so it
answers a question nobody asked. The specification's own reasoning for `min_cluster_size: 8`
assumes a background of about 1 case per km² per year; the real study area runs at 0.074, because
219,809 people at the state rate produce about 400 cases a year across 4,879 km².

The fix keeps the specified estimator and changes only how the flat clustering is taken out of it:
`HDBSCAN.dbscan_clustering(cut_distance)` cuts the fitted hierarchy at one density instead of
letting the tree choose. On the real study area this gives 5 clusters, all four planted clusters
recovered at 83% or better, and an index of 0.78. Controlled by `clustering.flat_clustering` in
`config/spatial.yaml`; set it to `tree_selection` to get the specified behaviour back.

The cut distance is 900 m. It is the only value tested that passes every acceptance check on both
the real study area and an independent synthetic one: 800 m scores better on the real data (index
0.84) but misses a ten-case cluster in the synthetic one, and 1,000 m does the reverse.

### A village holding a cluster is not necessarily a hotspot
Section 13.1 asks that the villages containing the two largest planted clusters be classified HOT.
That cannot be guaranteed, and the specification says why in section 8.6: Gi\* asks whether a
village *together with its neighbours* is unusually high. The largest planted cluster sits in a
village of 3,956 people whose six nearest neighbours are large, sparse and quiet; its own rate is
7.7 per 1,000 against a study-area 2.0, but the neighbourhood is ordinary and its z-score is 0.45.

Clustering and hotspot detection answer different questions, which is why both exist. The test
asserts what Gi\* can promise: such a village has a positive z-score and is never classified COLD.

Two further decisions: the self-weight is set explicitly with `fill_diagonal` before
row-standardising, rather than leaving the library to infer it; and `alternative="two-sided"` is
stated rather than inherited, because the library's default is one-sided and is changing in its
next major release. Two-sided is the convention for hotspot maps and the more conservative of the
two. The null check passes either way: across 50 datasets with no spatial structure, 0.00% of
villages were classified HOT_95 or stronger.

## Phase 6 decisions

- **The follow-up list is filtered in Python, not in SQL.** The published list is two hundred
  rows, so it is fetched once per request and filtered in memory. This is far inside the
  one-second target, and it means `/api/villages` and `/api/followup-list.csv` share one
  implementation: the exported file cannot disagree with the screen it was exported from. A
  single test asserts exactly that.
- **Sort fields are whitelisted.** A sort field that is not in the allowed list is refused with
  400 rather than passed on.
- **Map simplification tolerance is 0.0001 degrees**, about ten metres. On the real boundaries
  this takes the payload from 218 kB to 201 kB, against a limit of 1 MB; gzip then takes it
  further. Ten metres is well below what is visible at the zoom levels the map allows.

## Phase 8 decisions

- **Ingestion is three stages, not one.** Section 9 names `extract_new_files`,
  `validate_and_quarantine` and `load_silver` as separate tasks, so ingestion was restructured to
  match: every file reaches bronze exactly as received before any rule runs, validation records
  what fails against the bronze row number, and only rows nothing objected to are promoted. The
  single-command ingestion now calls these same three stages, so there is one implementation.
- **The DAG imports work on Airflow 2 and 3.** Airflow 3 moved the decorators into `airflow.sdk`
  and warns about the old paths; Airflow 2 has only the old paths. The file tries the new ones
  first and falls back, so it runs clean on either. The container pins 2.10.5, which is what the
  image provides; the DAG was loaded and its shape tested against Airflow 3.1.8, because Airflow 2
  does not support the Python version available in the build environment.
- **A skipped run still writes a `pipeline_run` row**, with status SKIPPED and the reason. A run
  that leaves no trace is indistinguishable from a run that never happened.
- **`record_run` uses the all-done trigger rule**, so a run that fails is recorded as FAILED
  rather than left saying RUNNING for ever.

## Decisions taken inside the Phase 1 tool
- **Administrative levels are not hard-coded.** India's OpenStreetMap admin levels are inconsistent:
  the India wiki page puts Block or Revenue Circle at level 7, while several state pages put District
  at 5 and Subdistrict at 6. The tool queries levels 5 and 6 for districts and 6, 7 and 8 for blocks,
  then decides by name and by containment. Where more than one level covers a district, it keeps the
  level that divides that district into the most pieces, so villages never sit in two overlapping blocks.
- **Census population is not downloaded automatically**, for the licence reason above.
- **A village name that appears twice in the same block is never matched.** Guessing between two
  villages of the same name would put a wrong population on the map with nothing to show it is wrong.
  Those villages get the block median and `population_is_estimated = true`.
- **Name normalisation never drops words.** Dropping a suffix such as Kalan or Khurd would merge two
  genuinely different neighbouring villages.
- **Village codes** are the Census 2011 code where a village matched, otherwise an official code
  found in OpenStreetMap tags, otherwise a recorded `UNMATCHED…` placeholder.
- **Voronoi cells are built across the whole study area at once** and only then clipped to each
  block, so cells on either side of a block or district border still touch. The neighbour graph, and
  therefore the connectivity requirement, depends on this.
