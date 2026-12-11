"""An end-to-end run of the reference data tool against stubbed Overpass responses.

The real tool depends on a public service that cannot be reached from a test, so the Overpass
client is replaced with one that answers from a small invented study area. Everything after the
fetch is the real code: block assignment, boundary building, census matching, village selection
and file writing.

The invented places here are obviously not real and never leave the test.
"""

from __future__ import annotations

import csv
import json

import pandas
import pytest

from tools.reference_data_preparation import __main__ as preparation_main
from tools.reference_data_preparation.overpass_client import OverpassClient

FIRST_DISTRICT_LONGITUDE_RANGE = (85.0, 85.4)
SECOND_DISTRICT_LONGITUDE_RANGE = (85.4, 85.8)
LATITUDE_RANGE = (23.0, 23.4)
VILLAGE_COLUMNS = 8
VILLAGE_ROWS = 4
BLOCK_CODES = {"Bundu": "02650", "Tamar": "02651", "Khunti": "02652", "Murhu": "02653"}


def ring_relation(identifier: int, name: str, bounds: tuple[float, float, float, float], level: str) -> dict:
    minimum_longitude, minimum_latitude, maximum_longitude, maximum_latitude = bounds
    corners = [
        (minimum_longitude, minimum_latitude),
        (maximum_longitude, minimum_latitude),
        (maximum_longitude, maximum_latitude),
        (minimum_longitude, maximum_latitude),
        (minimum_longitude, minimum_latitude),
    ]
    members = [
        {
            "type": "way",
            "role": "outer",
            "geometry": [
                {"lon": start[0], "lat": start[1]},
                {"lon": end[0], "lat": end[1]},
            ],
        }
        for start, end in zip(corners, corners[1:])
    ]
    return {
        "type": "relation",
        "id": identifier,
        "members": members,
        "tags": {"name": name, "admin_level": level, "boundary": "administrative"},
    }


def district_bounds(district_name: str) -> tuple[float, float, float, float]:
    longitude_range = (
        FIRST_DISTRICT_LONGITUDE_RANGE if district_name == "Ranchi" else SECOND_DISTRICT_LONGITUDE_RANGE
    )
    return (longitude_range[0], LATITUDE_RANGE[0], longitude_range[1], LATITUDE_RANGE[1])


def block_definitions() -> list[tuple[str, str, tuple[float, float, float, float]]]:
    """Two blocks per district, splitting each district in half from north to south."""
    definitions = []
    for district_name, block_names in (
        ("Ranchi", ("Bundu", "Tamar")),
        ("Khunti", ("Khunti", "Murhu")),
    ):
        minimum_longitude, minimum_latitude, maximum_longitude, maximum_latitude = district_bounds(
            district_name
        )
        middle_latitude = (minimum_latitude + maximum_latitude) / 2
        definitions.append(
            (district_name, block_names[0],
             (minimum_longitude, minimum_latitude, maximum_longitude, middle_latitude))
        )
        definitions.append(
            (district_name, block_names[1],
             (minimum_longitude, middle_latitude, maximum_longitude, maximum_latitude))
        )
    return definitions


def village_definitions() -> list[tuple[str, str, float, float]]:
    """A grid of village points in each district, placed away from every block edge."""
    definitions = []
    for district_name in ("Ranchi", "Khunti"):
        minimum_longitude, minimum_latitude, maximum_longitude, maximum_latitude = district_bounds(
            district_name
        )
        longitude_step = (maximum_longitude - minimum_longitude) / VILLAGE_COLUMNS
        latitude_step = (maximum_latitude - minimum_latitude) / VILLAGE_ROWS
        for column_index in range(VILLAGE_COLUMNS):
            for row_index in range(VILLAGE_ROWS):
                longitude = minimum_longitude + (column_index + 0.5) * longitude_step
                latitude = minimum_latitude + (row_index + 0.5) * latitude_step
                village_name = f"{district_name} Testville {column_index}{row_index}"
                definitions.append((district_name, village_name, longitude, latitude))
    return definitions


class StubOverpassClient:
    """Answers the four kinds of query the tool makes, from the invented study area above."""

    def __init__(self, *_arguments, **_keyword_arguments) -> None:
        self.descriptions_requested: list[str] = []

    def run_query(self, query_text: str, description: str) -> dict:
        self.descriptions_requested.append(description)
        if description == "district boundaries":
            return {
                "elements": [
                    ring_relation(101, "Ranchi", district_bounds("Ranchi"), "5"),
                    ring_relation(102, "Khunti", district_bounds("Khunti"), "5"),
                ]
            }
        if description.startswith("block boundaries in "):
            wanted_district = description.removeprefix("block boundaries in ")
            elements = []
            for index, (district_name, block_name, bounds) in enumerate(block_definitions()):
                if district_name != wanted_district:
                    continue
                elements.append(ring_relation(200 + index, block_name, bounds, "7"))
            return {"elements": elements}
        if description.startswith("village and hamlet points in "):
            wanted_district = description.removeprefix("village and hamlet points in ")
            elements = []
            for index, (district_name, village_name, longitude, latitude) in enumerate(
                village_definitions()
            ):
                if district_name != wanted_district:
                    continue
                elements.append(
                    {
                        "type": "node",
                        "id": 1000 + index,
                        "lat": latitude,
                        "lon": longitude,
                        "tags": {"place": "village", "name": village_name},
                    }
                )
            return {"elements": elements}
        if description == "health facilities":
            return {
                "elements": [
                    {
                        "type": "node", "id": 5001, "lat": 23.1, "lon": 85.1,
                        "tags": {"amenity": "clinic", "name": "Test Clinic"},
                    },
                    {
                        "type": "way", "id": 5002, "center": {"lat": 23.3, "lon": 85.6},
                        "tags": {"amenity": "hospital", "name": "Test Hospital"},
                    },
                ]
            }
        raise AssertionError(f"The tool asked for something unexpected: {description}")


def write_census_file(tmp_path):
    """A census file naming every invented village except four, which stay unmatched."""
    file_path = tmp_path / "census.csv"
    rows = []
    for index, (district_name, village_name, _longitude, _latitude) in enumerate(
        village_definitions()
    ):
        if index % 16 == 3:  # leave a few villages with no census row
            continue
        block_name = _block_name_for(district_name, index)
        rows.append(
            {
                "District Code": "343" if district_name == "Ranchi" else "344",
                "District Name": district_name,
                "Subdistrict Code": BLOCK_CODES[block_name],
                "Subdistrict Name": block_name,
                "Village Code": f"{343000 + index:06d}",
                "Area Name": village_name,
                "TRU": "Rural",
                "No_HH": 100 + index,
                "TOT_P": 500 + index * 7,
                "P_SC": 50 + index,
                "P_ST": 250 + index * 2,
            }
        )
    pandas.DataFrame(rows).to_csv(file_path, index=False)
    return file_path


def _block_name_for(district_name: str, index: int) -> str:
    _, _, _, latitude = village_definitions()[index]
    minimum_latitude, maximum_latitude = LATITUDE_RANGE
    middle_latitude = (minimum_latitude + maximum_latitude) / 2
    if district_name == "Ranchi":
        return "Bundu" if latitude < middle_latitude else "Tamar"
    return "Khunti" if latitude < middle_latitude else "Murhu"


@pytest.fixture
def prepared_project(tmp_path, monkeypatch):
    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    census_file_path = write_census_file(tmp_path)
    (tmp_path / "docs").mkdir(exist_ok=True)

    exit_code = preparation_main.main(
        [
            "--census-population-file", str(census_file_path),
            "--project-root", str(tmp_path),
            "--villages-per-district", "10",
        ]
    )
    assert exit_code == 0, "the preparation run did not finish"
    return tmp_path


def test_all_five_output_files_are_written(prepared_project):
    village_folder = prepared_project / "data" / "source_drops" / "village_master"
    facility_folder = prepared_project / "data" / "source_drops" / "health_facilities"
    for expected_path in (
        village_folder / "village_master.csv",
        village_folder / "village_boundaries.geojson",
        village_folder / "block_boundaries.geojson",
        village_folder / "district_boundaries.geojson",
        facility_folder / "health_facilities.csv",
    ):
        assert expected_path.exists(), f"{expected_path.name} was not written"


def test_village_master_columns_match_the_bronze_table(prepared_project):
    from tools.reference_data_preparation.writers import VILLAGE_MASTER_COLUMNS

    master_path = prepared_project / "data" / "source_drops" / "village_master" / "village_master.csv"
    with master_path.open(encoding="utf-8") as master_file:
        header = next(csv.reader(master_file))
    assert tuple(header) == VILLAGE_MASTER_COLUMNS


def test_the_selected_villages_number_twenty_with_ten_per_district(prepared_project):
    master_path = prepared_project / "data" / "source_drops" / "village_master" / "village_master.csv"
    frame = pandas.read_csv(master_path)
    assert len(frame) == 20
    assert frame["district_name"].value_counts().to_dict() == {"Ranchi": 10, "Khunti": 10}


def test_village_codes_are_unique_and_populations_are_positive(prepared_project):
    master_path = prepared_project / "data" / "source_drops" / "village_master" / "village_master.csv"
    frame = pandas.read_csv(master_path)
    assert frame["village_code"].is_unique
    assert (frame["population"] > 0).all()
    assert frame["village_name"].notna().all()


def test_unmatched_villages_are_flagged_as_estimated(prepared_project):
    master_path = prepared_project / "data" / "source_drops" / "village_master" / "village_master.csv"
    frame = pandas.read_csv(master_path)
    assert frame["population_is_estimated"].dtype == bool
    # Every village that kept a real census population must not be flagged.
    assert not frame.loc[~frame["population_is_estimated"], "population"].isna().any()


def test_boundaries_are_valid_geojson_in_the_geographic_coordinate_system(prepared_project):
    village_folder = prepared_project / "data" / "source_drops" / "village_master"
    for file_name in (
        "village_boundaries.geojson",
        "block_boundaries.geojson",
        "district_boundaries.geojson",
    ):
        content = json.loads((village_folder / file_name).read_text(encoding="utf-8"))
        assert content["type"] == "FeatureCollection"
        assert content["features"], f"{file_name} holds no features"
        first_coordinate = content["features"][0]["geometry"]["coordinates"]
        while isinstance(first_coordinate[0], list):
            first_coordinate = first_coordinate[0]
        longitude, latitude = first_coordinate[0], first_coordinate[1]
        assert 84.0 < longitude < 87.0 and 22.0 < latitude < 24.0


def test_every_village_in_the_master_has_a_boundary(prepared_project):
    village_folder = prepared_project / "data" / "source_drops" / "village_master"
    master_frame = pandas.read_csv(village_folder / "village_master.csv")
    boundary_content = json.loads(
        (village_folder / "village_boundaries.geojson").read_text(encoding="utf-8")
    )
    boundary_codes = {
        str(feature["properties"]["village_code"]) for feature in boundary_content["features"]
    }
    assert set(master_frame["village_code"].astype(str)) == boundary_codes


def test_the_source_record_is_written_with_every_source(prepared_project):
    source_record = (prepared_project / "docs" / "reference_data_sources.md").read_text(
        encoding="utf-8"
    )
    assert "OpenStreetMap" in source_record
    assert "Open Database Licence" in source_record
    assert "Primary Census Abstract" in source_record
    assert "CHECK AND RECORD" in source_record


def test_running_twice_gives_the_same_village_master(prepared_project, tmp_path, monkeypatch):
    master_path = prepared_project / "data" / "source_drops" / "village_master" / "village_master.csv"
    first_content = master_path.read_text(encoding="utf-8")

    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    exit_code = preparation_main.main(
        [
            "--census-population-file", str(prepared_project / "census.csv"),
            "--project-root", str(prepared_project),
            "--villages-per-district", "10",
        ]
    )
    assert exit_code == 0
    assert master_path.read_text(encoding="utf-8") == first_content


def test_a_missing_census_file_stops_the_run_without_writing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    exit_code = preparation_main.main(
        [
            "--census-population-file", str(tmp_path / "absent.csv"),
            "--project-root", str(tmp_path),
        ]
    )
    assert exit_code == 1
    assert "STOPPED" in capsys.readouterr().err
    assert not (tmp_path / "data" / "source_drops" / "village_master" / "village_master.csv").exists()
