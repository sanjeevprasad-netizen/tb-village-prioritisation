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

### Decisions taken inside the Phase 1 tool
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
