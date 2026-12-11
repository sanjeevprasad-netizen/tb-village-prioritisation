# Reference data sources

Written by `python -m tools.reference_data_preparation`. Each licence below must be
checked against the source before the data is used outside this project.

| Data | Source | Licence | Retrieved |
|---|---|---|---|
| District and block boundaries | OpenStreetMap via https://overpass-api.de/api/interpreter | Open Database Licence (ODbL) 1.0 — attribution required | 2026-12-10 |
| Health facilities | OpenStreetMap via https://overpass-api.de/api/interpreter | Open Database Licence (ODbL) 1.0 — attribution required | 2026-12-10 |
| Village population, households, scheduled tribe and caste share | Census of India 2011 Primary Census Abstract: [PosixPath('data/reference_input/DDW_PCA2019_2011_MDDS with UI.xlsx'), PosixPath('data/reference_input/DDW_PCA2020_2011_MDDS with UI.xlsx')] | CHECK AND RECORD — Office of the Registrar General and Census Commissioner, India | 2026-12-10 |
| Village boundary polygons | Built as Voronoi cells from OpenStreetMap village and hamlet points, clipped to block boundaries | Derived from OpenStreetMap — Open Database Licence (ODbL) 1.0 | 2026-12-10 |

## What this run produced

- 200 villages selected across 2 districts and 18 blocks.
- Village boundary source: voronoi.
- 0 villages have a population estimated from their block median (population_is_estimated = true).
- 416 health facilities.
- Match methods: NAME_WITHIN_BLOCK 192, NAME_WITHIN_STUDY_AREA 8.
