"""Tests for the preferred path: real village boundary polygons supplied as a file.

Also covers blocks of the same name in two different districts, which must not end up sharing
one block code.
"""

from __future__ import annotations

import geopandas
import pandas
import pytest
from shapely.geometry import box

from tests.reference_data.test_end_to_end_preparation import (
    BLOCK_CODES,
    LATITUDE_RANGE,
    StubOverpassClient,
    district_bounds,
    village_definitions,
    write_census_file,
    _block_name_for,
)
from tools.reference_data_preparation import __main__ as preparation_main
from tools.reference_data_preparation.configuration import SourceUnavailableError
from tools.reference_data_preparation.village_boundary_file import read_village_boundary_file

GEOGRAPHIC_COORDINATE_SYSTEM = 4326


def write_village_boundary_file(tmp_path, file_name: str = "village_boundaries_source.geojson"):
    """Square village polygons that tile each district, matching the invented village grid."""
    rows = []
    for index, (district_name, village_name, longitude, latitude) in enumerate(
        village_definitions()
    ):
        minimum_longitude, minimum_latitude, maximum_longitude, maximum_latitude = district_bounds(
            district_name
        )
        half_width = (maximum_longitude - minimum_longitude) / 8 / 2
        half_height = (maximum_latitude - minimum_latitude) / 4 / 2
        rows.append(
            {
                "NAME": village_name,
                "C_CODE11": f"{343000 + index:06d}",
                "TEHSIL": _block_name_for(district_name, index),
                "DISTRICT": district_name,
                "geometry": box(
                    longitude - half_width,
                    latitude - half_height,
                    longitude + half_width,
                    latitude + half_height,
                ),
            }
        )
    frame = geopandas.GeoDataFrame(
        rows, geometry="geometry", crs=f"EPSG:{GEOGRAPHIC_COORDINATE_SYSTEM}"
    )
    file_path = tmp_path / file_name
    frame.to_file(file_path, driver="GeoJSON")
    return file_path


def test_reading_a_boundary_file_recognises_its_columns(tmp_path):
    file_path = write_village_boundary_file(tmp_path)
    frame = read_village_boundary_file(file_path, ("Ranchi", "Khunti"), GEOGRAPHIC_COORDINATE_SYSTEM)
    assert len(frame) == len(village_definitions())
    assert frame["official_code_from_boundary_file"].iloc[0] == "343000"
    assert set(frame["district_name_from_boundary_file"]) == {"Ranchi", "Khunti"}


def test_a_boundary_file_without_a_coordinate_system_is_refused(tmp_path):
    frame = geopandas.GeoDataFrame(
        [{"NAME": "Somewhere", "geometry": box(0, 0, 1, 1)}], geometry="geometry"
    )
    file_path = tmp_path / "no_coordinate_system.geojson"
    frame.to_file(file_path, driver="GeoJSON")
    # GeoJSON always reports EPSG:4326, so remove the file's own idea of its coordinate system.
    written_frame = geopandas.read_file(file_path)
    written_frame.crs = None
    written_frame.to_file(file_path, driver="GeoJSON")

    read_frame = geopandas.read_file(file_path)
    if read_frame.crs is not None:
        pytest.skip("this geopandas version always attaches a coordinate system to GeoJSON")
    with pytest.raises(SourceUnavailableError, match="coordinate system"):
        read_village_boundary_file(file_path, ("Ranchi",), GEOGRAPHIC_COORDINATE_SYSTEM)


def test_a_boundary_file_with_no_name_column_is_refused(tmp_path):
    frame = geopandas.GeoDataFrame(
        [{"SOMETHING": "x", "geometry": box(85.0, 23.0, 85.1, 23.1)}],
        geometry="geometry",
        crs="EPSG:4326",
    )
    file_path = tmp_path / "no_name_column.geojson"
    frame.to_file(file_path, driver="GeoJSON")
    with pytest.raises(SourceUnavailableError, match="recognised as the village name"):
        read_village_boundary_file(file_path, ("Ranchi",), GEOGRAPHIC_COORDINATE_SYSTEM)


def test_a_full_run_with_real_boundaries_marks_them_official(tmp_path, monkeypatch):
    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    census_file_path = write_census_file(tmp_path)
    boundary_file_path = write_village_boundary_file(tmp_path)

    exit_code = preparation_main.main(
        [
            "--census-population-file", str(census_file_path),
            "--village-boundary-file", str(boundary_file_path),
            "--project-root", str(tmp_path),
            "--villages-per-district", "10",
        ]
    )
    assert exit_code == 0

    master_frame = pandas.read_csv(
        tmp_path / "data" / "source_drops" / "village_master" / "village_master.csv"
    )
    assert len(master_frame) == 20
    assert set(master_frame["boundary_source"]) == {"official"}
    assert master_frame["village_code"].is_unique
    source_record = (tmp_path / "docs" / "reference_data_sources.md").read_text(encoding="utf-8")
    assert "Village boundary source: official" in source_record


def test_blocks_of_the_same_name_in_two_districts_keep_different_codes(tmp_path, monkeypatch):
    """A census file where both districts hold a block called Khunti must still load.

    Keying block codes by name alone would give both blocks the same code and lose one of them.
    """
    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)

    rows = []
    for index, (district_name, village_name, _longitude, _latitude) in enumerate(
        village_definitions()
    ):
        block_name = _block_name_for(district_name, index)
        # Rename the first block of each district to the same name.
        if block_name in ("Bundu", "Khunti"):
            block_name = "Khunti"
        rows.append(
            {
                "District Code": "343" if district_name == "Ranchi" else "344",
                "District Name": district_name,
                "Subdistrict Code": (
                    "02650" if district_name == "Ranchi" else "02652"
                ) if block_name == "Khunti" else BLOCK_CODES[block_name],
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
    census_file_path = tmp_path / "census_with_repeated_block_name.csv"
    pandas.DataFrame(rows).to_csv(census_file_path, index=False)

    class RenamingStub(StubOverpassClient):
        def run_query(self, query_text: str, description: str) -> dict:
            response = super().run_query(query_text, description)
            if description.startswith("block boundaries in "):
                for element in response["elements"]:
                    if element["tags"]["name"] in ("Bundu", "Khunti"):
                        element["tags"]["name"] = "Khunti"
            return response

    monkeypatch.setattr(preparation_main, "OverpassClient", RenamingStub)
    exit_code = preparation_main.main(
        [
            "--census-population-file", str(census_file_path),
            "--project-root", str(tmp_path),
            "--villages-per-district", "10",
        ]
    )
    assert exit_code == 0

    master_frame = pandas.read_csv(
        tmp_path / "data" / "source_drops" / "village_master" / "village_master.csv"
    )
    blocks_named_khunti = master_frame[master_frame["block_name"] == "Khunti"]
    assert blocks_named_khunti["block_code"].nunique() == 2, (
        "the two blocks called Khunti must keep separate codes"
    )


def test_household_count_is_written_without_a_decimal_point(tmp_path, monkeypatch):
    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    census_file_path = write_census_file(tmp_path)
    assert (
        preparation_main.main(
            [
                "--census-population-file", str(census_file_path),
                "--project-root", str(tmp_path),
                "--villages-per-district", "10",
            ]
        )
        == 0
    )
    master_text = (
        tmp_path / "data" / "source_drops" / "village_master" / "village_master.csv"
    ).read_text(encoding="utf-8")
    assert ".0," not in master_text.split("\n")[1]


def test_dropping_unmatched_villages_leaves_every_population_real(tmp_path, monkeypatch):
    """OpenStreetMap hamlets that are not census villages are removed, not given a guess."""
    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    census_file_path = write_census_file(tmp_path)

    exit_code = preparation_main.main(
        [
            "--census-population-file", str(census_file_path),
            "--project-root", str(tmp_path),
            "--villages-per-district", "10",
            "--drop-unmatched-villages",
        ]
    )
    assert exit_code == 0

    master_frame = pandas.read_csv(
        tmp_path / "data" / "source_drops" / "village_master" / "village_master.csv"
    )
    assert len(master_frame) == 20
    assert not master_frame["population_is_estimated"].any()
    assert master_frame["household_count"].notna().all()


def test_rebuilt_boundaries_still_form_one_connected_area(tmp_path, monkeypatch):
    """After dropping villages the cells are rebuilt, so the kept ones still touch."""
    import geopandas
    from tools.reference_data_preparation.village_selection import (
        build_neighbour_graph,
        count_connected_components,
    )

    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    census_file_path = write_census_file(tmp_path)
    assert (
        preparation_main.main(
            [
                "--census-population-file", str(census_file_path),
                "--project-root", str(tmp_path),
                "--villages-per-district", "10",
                "--drop-unmatched-villages",
            ]
        )
        == 0
    )

    boundary_frame = geopandas.read_file(
        tmp_path / "data" / "source_drops" / "village_master" / "village_boundaries.geojson"
    ).to_crs("EPSG:32645")
    neighbours = build_neighbour_graph(boundary_frame, "village_code", 1.0)
    assert count_connected_components(list(boundary_frame["village_code"]), neighbours) == 1


def test_too_few_matches_stops_rather_than_writing_a_small_study_area(tmp_path, monkeypatch):
    monkeypatch.setattr(preparation_main, "OverpassClient", StubOverpassClient)
    census_file_path = write_census_file(tmp_path)
    exit_code = preparation_main.main(
        [
            "--census-population-file", str(census_file_path),
            "--project-root", str(tmp_path),
            "--villages-per-district", "40",
            "--drop-unmatched-villages",
        ]
    )
    assert exit_code == 1
