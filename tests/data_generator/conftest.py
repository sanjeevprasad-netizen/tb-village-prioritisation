"""A small invented study area for the generator tests.

The villages here are obviously not real and never leave the test. Using a fixture rather than
the real Phase 1 output keeps the tests fast and lets them run before Phase 1 has ever been run.
"""

from __future__ import annotations

import geopandas
import pandas
import pytest
from shapely.geometry import box

# Near Ranchi, so that the UTM zone 45N projection behaves as it does in the real study area.
WESTERN_LONGITUDE = 85.0
SOUTHERN_LATITUDE = 23.0
# About 5 km in each direction at this latitude.
VILLAGE_WIDTH_DEGREES = 0.05
VILLAGE_HEIGHT_DEGREES = 0.045
COLUMNS_PER_DISTRICT = 4
ROWS_PER_DISTRICT = 3


def village_definitions() -> list[dict]:
    definitions = []
    for district_index, district_name in enumerate(("Ranchi", "Khunti")):
        for column_index in range(COLUMNS_PER_DISTRICT):
            for row_index in range(ROWS_PER_DISTRICT):
                absolute_column = district_index * COLUMNS_PER_DISTRICT + column_index
                western = WESTERN_LONGITUDE + absolute_column * VILLAGE_WIDTH_DEGREES
                southern = SOUTHERN_LATITUDE + row_index * VILLAGE_HEIGHT_DEGREES
                sequence = len(definitions)
                definitions.append(
                    {
                        "village_code": f"{400000 + sequence}",
                        "village_name": f"Testville {sequence:02d}",
                        "block_code": f"B{district_index}{row_index}",
                        "block_name": f"Testblock {district_index}{row_index}",
                        "district_code": "364" if district_name == "Ranchi" else "365",
                        "district_name": district_name,
                        "state_name": "Jharkhand",
                        "population": 400 + sequence * 150,
                        "household_count": 80 + sequence * 30,
                        "scheduled_tribe_population_percentage": 10.0 + sequence * 2.5,
                        "scheduled_caste_population_percentage": 5.0,
                        "population_is_estimated": False,
                        "latitude": southern + VILLAGE_HEIGHT_DEGREES / 2,
                        "longitude": western + VILLAGE_WIDTH_DEGREES / 2,
                        "boundary_source": "voronoi",
                        "geometry": box(
                            western,
                            southern,
                            western + VILLAGE_WIDTH_DEGREES,
                            southern + VILLAGE_HEIGHT_DEGREES,
                        ),
                    }
                )
    return definitions


@pytest.fixture
def prepared_reference_data(tmp_path):
    """Write village_master.csv, village_boundaries.geojson and health_facilities.csv."""
    definitions = village_definitions()
    village_folder = tmp_path / "data" / "source_drops" / "village_master"
    facility_folder = tmp_path / "data" / "source_drops" / "health_facilities"
    village_folder.mkdir(parents=True)
    facility_folder.mkdir(parents=True)

    master_frame = pandas.DataFrame(
        [{key: value for key, value in row.items() if key != "geometry"} for row in definitions]
    )
    master_frame.to_csv(village_folder / "village_master.csv", index=False)

    boundary_frame = geopandas.GeoDataFrame(
        [
            {
                "village_code": row["village_code"],
                "village_name": row["village_name"],
                "block_code": row["block_code"],
                "boundary_source": row["boundary_source"],
                "geometry": row["geometry"],
            }
            for row in definitions
        ],
        geometry="geometry",
        crs="EPSG:4326",
    )
    boundary_frame.to_file(village_folder / "village_boundaries.geojson", driver="GeoJSON")

    pandas.DataFrame(
        [
            {"facility_name": "Test Clinic", "facility_type": "clinic",
             "openstreetmap_identifier": 1, "latitude": 23.02, "longitude": 85.02},
            {"facility_name": "Test Hospital", "facility_type": "hospital",
             "openstreetmap_identifier": 2, "latitude": 23.10, "longitude": 85.35},
        ]
    ).to_csv(facility_folder / "health_facilities.csv", index=False)

    return tmp_path
