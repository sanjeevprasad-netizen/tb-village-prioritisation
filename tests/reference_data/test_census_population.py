"""Tests for reading a Census 2011 Primary Census Abstract file."""

from __future__ import annotations

import pandas
import pytest

from tools.reference_data_preparation.census_population import read_census_population_file
from tools.reference_data_preparation.configuration import SourceUnavailableError

DISTRICT_NAMES = ("Ranchi", "Khunti")


def write_census_file(tmp_path, rows: list[dict], file_name: str = "census.csv"):
    file_path = tmp_path / file_name
    pandas.DataFrame(rows).to_csv(file_path, index=False)
    return file_path


def official_style_rows() -> list[dict]:
    """Rows written with the column names the official workbook uses."""
    return [
        {
            "District Code": "343", "District Name": "Ranchi",
            "Subdistrict Code": "02650", "Subdistrict Name": "Bundu",
            "Village Code": "0343001", "Area Name": "Bundu", "TRU": "Rural",
            "No_HH": "240", "TOT_P": "1200", "P_SC": "120", "P_ST": "600",
        },
        {
            "District Code": "343", "District Name": "Ranchi",
            "Subdistrict Code": "02650", "Subdistrict Name": "Bundu",
            "Village Code": "0343002", "Area Name": "Hesa Piri", "TRU": "Total",
            "No_HH": "160", "TOT_P": "800", "P_SC": "80", "P_ST": "400",
        },
        {
            "District Code": "343", "District Name": "Ranchi",
            "Subdistrict Code": "02650", "Subdistrict Name": "Bundu",
            "Village Code": "0343002", "Area Name": "Hesa Piri", "TRU": "Rural",
            "No_HH": "160", "TOT_P": "800", "P_SC": "80", "P_ST": "400",
        },
        {
            "District Code": "360", "District Name": "Hazaribagh",
            "Subdistrict Code": "02644", "Subdistrict Name": "Chauparan",
            "Village Code": "0360001", "Area Name": "Elsewhere", "TRU": "Rural",
            "No_HH": "100", "TOT_P": "500", "P_SC": "50", "P_ST": "250",
        },
    ]


def test_reads_the_official_column_names(tmp_path):
    file_path = write_census_file(tmp_path, official_style_rows())
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert set(frame["village_name"]) == {"Bundu", "Hesa Piri"}
    assert frame["population"].tolist() == [1200.0, 800.0]


def test_keeps_only_rural_rows_so_villages_are_not_counted_twice(tmp_path):
    file_path = write_census_file(tmp_path, official_style_rows())
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert len(frame) == 2


def test_rows_outside_the_study_districts_are_dropped(tmp_path):
    file_path = write_census_file(tmp_path, official_style_rows())
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert "Elsewhere" not in set(frame["village_name"])


def test_leading_zeros_are_removed_from_codes(tmp_path):
    file_path = write_census_file(tmp_path, official_style_rows())
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert frame["village_code"].tolist() == ["343001", "343002"]


def test_an_alternative_column_layout_is_recognised(tmp_path):
    rows = [
        {
            "district": "Ranchi", "block_name": "Bundu", "villagecode": "343001",
            "village_name": "Bundu", "total_population": "1200", "households": "240",
        }
    ]
    file_path = write_census_file(tmp_path, rows)
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert frame["population"].tolist() == [1200.0]
    assert frame["subdistrict_name"].tolist() == ["Bundu"]


def test_a_missing_file_stops_with_a_clear_message(tmp_path):
    with pytest.raises(SourceUnavailableError, match="does not exist"):
        read_census_population_file(tmp_path / "absent.csv", DISTRICT_NAMES)


def test_a_file_without_a_population_column_stops(tmp_path):
    file_path = write_census_file(
        tmp_path, [{"District Name": "Ranchi", "Area Name": "Bundu", "Something Else": "1"}]
    )
    with pytest.raises(SourceUnavailableError, match="no column recognised"):
        read_census_population_file(file_path, DISTRICT_NAMES)


def test_a_file_without_the_study_districts_stops(tmp_path):
    rows = [
        {
            "District Name": "Hazaribagh", "Area Name": "Elsewhere", "TRU": "Rural",
            "TOT_P": "500", "Village Code": "1",
        }
    ]
    file_path = write_census_file(tmp_path, rows)
    with pytest.raises(SourceUnavailableError, match="no rows for"):
        read_census_population_file(file_path, DISTRICT_NAMES)


def test_rows_with_no_population_are_dropped(tmp_path):
    rows = official_style_rows() + [
        {
            "District Code": "344", "District Name": "Khunti",
            "Subdistrict Code": "02660", "Subdistrict Name": "Khunti",
            "Village Code": "0344001", "Area Name": "Empty", "TRU": "Rural",
            "No_HH": "", "TOT_P": "", "P_SC": "", "P_ST": "",
        }
    ]
    file_path = write_census_file(tmp_path, rows)
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert "Empty" not in set(frame["village_name"])


def test_two_district_files_are_read_together(tmp_path):
    """The abstract is published one district at a time, so two files must combine."""
    from tools.reference_data_preparation.census_population import read_census_population_files

    ranchi_rows = [
        {
            "District Name": "Ranchi", "Subdistrict Name": "Bundu", "Village Code": "0343001",
            "Area Name": "Bundu", "TRU": "Rural", "TOT_P": "1200", "No_HH": "240",
        }
    ]
    khunti_rows = [
        {
            "District Name": "Khunti", "Subdistrict Name": "Murhu", "Village Code": "0344001",
            "Area Name": "Murhu", "TRU": "Rural", "TOT_P": "900", "No_HH": "180",
        }
    ]
    ranchi_path = write_census_file(tmp_path, ranchi_rows, "ranchi.csv")
    khunti_path = write_census_file(tmp_path, khunti_rows, "khunti.csv")

    frame = read_census_population_files([ranchi_path, khunti_path], DISTRICT_NAMES)
    assert set(frame["district_name"]) == {"Ranchi", "Khunti"}
    assert frame["population"].tolist() == [1200.0, 900.0]


def test_a_village_repeated_across_files_is_kept_once(tmp_path):
    from tools.reference_data_preparation.census_population import read_census_population_files

    shared_row = {
        "District Name": "Ranchi", "Subdistrict Name": "Bundu", "Village Code": "0343001",
        "Area Name": "Bundu", "TRU": "Rural", "TOT_P": "1200", "No_HH": "240",
    }
    first_path = write_census_file(tmp_path, [shared_row], "first.csv")
    second_path = write_census_file(tmp_path, [shared_row], "second.csv")

    frame = read_census_population_files([first_path, second_path], DISTRICT_NAMES)
    assert len(frame) == 1


def test_a_file_for_another_district_is_tolerated_when_combined(tmp_path, capsys):
    """One file covering only Ranchi must not stop the run; it warns about the missing district."""
    from tools.reference_data_preparation.census_population import read_census_population_files

    ranchi_path = write_census_file(
        tmp_path,
        [{
            "District Name": "Ranchi", "Subdistrict Name": "Bundu", "Village Code": "0343001",
            "Area Name": "Bundu", "TRU": "Rural", "TOT_P": "1200", "No_HH": "240",
        }],
        "ranchi_only.csv",
    )
    frame = read_census_population_files([ranchi_path], DISTRICT_NAMES)
    assert len(frame) == 1
    assert "no census rows for Khunti" in capsys.readouterr().out


# --- The official hierarchical workbook (file names beginning DDW_PCA) --------------------------

def data_dissemination_wing_rows() -> list[dict]:
    """The real workbook's shape: codes in the key columns, names only on their own level's row."""
    def row(level, district, subdistrict, village, name, residence, households, population):
        return {
            "State": "20", "District": district, "Subdistt": subdistrict,
            "Town/Village": village, "Ward": "0000", "EB": "000000", "Level": level,
            "Name": name, "TRU": residence, "No_HH": households, "TOT_P": population,
            "P_SC": "10", "P_ST": "100",
        }

    return [
        row("DISTRICT", "364", "00000", "000000", "Ranchi", "Total", "569444", "2914253"),
        row("DISTRICT", "364", "00000", "000000", "Ranchi", "Rural", "326235", "1656918"),
        row("SUB-DISTRICT", "364", "02682", "000000", "Burmu", "Rural", "16974", "89889"),
        row("VILLAGE", "364", "02682", "373367", "Sarle", "Rural", "392", "2011"),
        row("VILLAGE", "364", "02682", "373368", "Siram", "Rural", "165", "846"),
        row("SUB-DISTRICT", "364", "02683", "000000", "Bundu", "Rural", "9000", "45000"),
        row("VILLAGE", "364", "02683", "373400", "Hesa", "Rural", "100", "500"),
    ]


def test_the_official_layout_is_recognised():
    from tools.reference_data_preparation.census_population import (
        is_data_dissemination_wing_layout,
    )

    columns = list(data_dissemination_wing_rows()[0])
    assert is_data_dissemination_wing_layout(columns)
    assert not is_data_dissemination_wing_layout(["District Name", "Area Name", "TOT_P"])


def test_only_village_rows_are_kept_from_the_official_layout(tmp_path):
    file_path = write_census_file(tmp_path, data_dissemination_wing_rows(), "ddw.csv")
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert sorted(frame["village_name"]) == ["Hesa", "Sarle", "Siram"]
    # The district total of 1,656,918 must not be mistaken for a village.
    assert frame["population"].max() == 2011.0


def test_district_and_block_names_are_carried_down_to_villages(tmp_path):
    file_path = write_census_file(tmp_path, data_dissemination_wing_rows(), "ddw.csv")
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert set(frame["district_name"]) == {"Ranchi"}
    assert dict(zip(frame["village_name"], frame["subdistrict_name"])) == {
        "Sarle": "Burmu", "Siram": "Burmu", "Hesa": "Bundu",
    }


def test_the_village_code_comes_from_the_town_village_column(tmp_path):
    file_path = write_census_file(tmp_path, data_dissemination_wing_rows(), "ddw.csv")
    frame = read_census_population_file(file_path, DISTRICT_NAMES)
    assert sorted(frame["village_code"]) == ["373367", "373368", "373400"]


def test_a_workbook_with_no_village_rows_is_refused(tmp_path):
    district_only_rows = [
        row for row in data_dissemination_wing_rows() if row["Level"] != "VILLAGE"
    ]
    file_path = write_census_file(tmp_path, district_only_rows, "ddw_totals_only.csv")
    with pytest.raises(SourceUnavailableError, match="no rows at VILLAGE level"):
        read_census_population_file(file_path, DISTRICT_NAMES)
