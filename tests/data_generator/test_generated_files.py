"""End-to-end tests for the synthetic data generator, against an invented study area."""

from __future__ import annotations

import glob
import itertools
from datetime import date

import geopandas
import pandas
import pytest

from tools.data_generator import __main__ as generator_main
from tools.data_generator.case_generation import random_points_in_polygon, reporting_months

END_MONTH = "2026-11"
MONTH_COUNT = 12


@pytest.fixture
def generated_project(prepared_reference_data):
    exit_code = generator_main.main(
        [
            "--months", str(MONTH_COUNT),
            "--seed", "42",
            "--end-month", END_MONTH,
            "--project-root", str(prepared_reference_data),
        ]
    )
    assert exit_code == 0, "the generator did not finish"
    return prepared_reference_data


def read_indicator_rows(project_root) -> pandas.DataFrame:
    paths = sorted(glob.glob(str(project_root / "data/source_drops/indicators_monthly/*.csv")))
    return pandas.concat([pandas.read_csv(path, dtype=str) for path in paths], ignore_index=True)


def read_case_rows(project_root) -> pandas.DataFrame:
    paths = sorted(glob.glob(str(project_root / "data/source_drops/cases_monthly/*.csv")))
    return pandas.concat([pandas.read_csv(path, dtype=str) for path in paths], ignore_index=True)


# --- shape of the output -----------------------------------------------------------------------

def test_one_file_is_written_for_every_month(generated_project):
    indicator_paths = glob.glob(str(generated_project / "data/source_drops/indicators_monthly/*.csv"))
    case_paths = glob.glob(str(generated_project / "data/source_drops/cases_monthly/*.csv"))
    assert len(indicator_paths) == MONTH_COUNT
    assert len(case_paths) == MONTH_COUNT


def test_the_files_have_the_columns_the_specification_names(generated_project):
    indicator_frame = read_indicator_rows(generated_project)
    assert list(indicator_frame.columns) == [
        "village_code", "reporting_month", "measure_code", "measure_value", "as_of_date",
    ]
    case_frame = read_case_rows(generated_project)
    assert list(case_frame.columns) == [
        "case_identifier", "notified_date", "latitude", "longitude",
    ]


def test_every_measure_code_appears_for_every_village_and_month(generated_project):
    indicator_frame = read_indicator_rows(generated_project)
    assert set(indicator_frame["measure_code"]) == {
        "PEOPLE_SCREENED", "PRESUMPTIVE_CASES", "CONFIRMED_CASES",
        "SCREENED_CONTACTS", "ASHA_WORKER_COUNT",
    }
    village_count = indicator_frame["village_code"].nunique()
    assert len(indicator_frame) == village_count * MONTH_COUNT * 5


def test_reporting_months_run_backwards_from_the_end_month():
    months = reporting_months(date(2026, 11, 1), 3)
    assert months == [date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)]


# --- cases -------------------------------------------------------------------------------------

def test_case_coordinates_are_longitude_and_latitude_not_projected_metres(generated_project):
    """A regression guard: the points are built in metres and must be converted before writing."""
    case_frame = read_case_rows(generated_project)
    longitudes = case_frame["longitude"].astype(float)
    latitudes = case_frame["latitude"].astype(float)
    assert longitudes.between(84.0, 87.0).all()
    assert latitudes.between(22.0, 24.0).all()


def test_every_case_falls_inside_a_village(generated_project):
    """The pipeline rejects a case outside every village polygon, so none may be generated."""
    case_frame = read_case_rows(generated_project)
    boundary_frame = geopandas.read_file(
        generated_project / "data/source_drops/village_master/village_boundaries.geojson"
    )
    case_points = geopandas.GeoDataFrame(
        case_frame,
        geometry=geopandas.points_from_xy(
            case_frame["longitude"].astype(float), case_frame["latitude"].astype(float)
        ),
        crs="EPSG:4326",
    )
    joined = geopandas.sjoin(
        case_points, boundary_frame[["village_code", "geometry"]], how="left", predicate="within"
    )
    assert joined["village_code"].notna().all()


def test_case_identifiers_are_unique(generated_project):
    assert read_case_rows(generated_project)["case_identifier"].is_unique


def test_confirmed_cases_measure_equals_the_number_of_case_rows(generated_project):
    """Rule 10.3 raises a warning when these disagree, so the generator must keep them equal."""
    case_frame = read_case_rows(generated_project)
    boundary_frame = geopandas.read_file(
        generated_project / "data/source_drops/village_master/village_boundaries.geojson"
    )
    case_points = geopandas.GeoDataFrame(
        case_frame,
        geometry=geopandas.points_from_xy(
            case_frame["longitude"].astype(float), case_frame["latitude"].astype(float)
        ),
        crs="EPSG:4326",
    )
    joined = geopandas.sjoin(
        case_points, boundary_frame[["village_code", "geometry"]], how="left", predicate="within"
    )
    joined["reporting_month"] = pandas.to_datetime(joined["notified_date"]).dt.strftime("%Y-%m-01")
    counted = joined.groupby(["village_code", "reporting_month"]).size().rename("case_row_count")

    indicator_frame = read_indicator_rows(generated_project)
    confirmed = indicator_frame[
        (indicator_frame["measure_code"] == "CONFIRMED_CASES")
        & indicator_frame["measure_value"].notna()
    ].copy()
    confirmed = confirmed.join(counted, on=["village_code", "reporting_month"])
    confirmed["case_row_count"] = confirmed["case_row_count"].fillna(0)

    assert (confirmed["measure_value"].astype(float) == confirmed["case_row_count"]).all()


# --- planted clusters --------------------------------------------------------------------------

def test_four_clusters_are_planted_with_the_sizes_in_the_configuration(generated_project):
    truth_frame = pandas.read_csv(
        generated_project / "data/planted_truth/planted_clusters.csv", dtype=str
    )
    planted = truth_frame[truth_frame["planted_cluster_number"].notna()]
    sizes = planted["planted_cluster_number"].value_counts().sort_index().tolist()
    assert sorted(sizes, reverse=True) == [35, 25, 18, 10]


def test_the_answer_key_covers_every_case_including_background_ones(generated_project):
    truth_frame = pandas.read_csv(
        generated_project / "data/planted_truth/planted_clusters.csv", dtype=str
    )
    case_frame = read_case_rows(generated_project)
    assert set(truth_frame["case_identifier"]) == set(case_frame["case_identifier"])


def test_clusters_sit_two_per_district_and_far_enough_apart(generated_project):
    truth_frame = pandas.read_csv(
        generated_project / "data/planted_truth/planted_clusters.csv", dtype=str
    )
    planted = truth_frame[truth_frame["planted_cluster_number"].notna()]
    case_frame = read_case_rows(generated_project).merge(planted, on="case_identifier")
    master_frame = pandas.read_csv(
        generated_project / "data/source_drops/village_master/village_master.csv",
        dtype={"village_code": str},
    )
    boundary_frame = geopandas.read_file(
        generated_project / "data/source_drops/village_master/village_boundaries.geojson"
    )
    case_points = geopandas.GeoDataFrame(
        case_frame,
        geometry=geopandas.points_from_xy(
            case_frame["longitude"].astype(float), case_frame["latitude"].astype(float)
        ),
        crs="EPSG:4326",
    )
    joined = geopandas.sjoin(
        case_points, boundary_frame[["village_code", "geometry"]], how="left", predicate="within"
    ).merge(master_frame[["village_code", "district_name"]], on="village_code")

    districts = joined.groupby("planted_cluster_number")["district_name"].agg(
        lambda names: names.mode()[0]
    )
    assert sorted(districts.value_counts().tolist()) == [2, 2]

    centres = (
        joined.to_crs("EPSG:32645").dissolve("planted_cluster_number").geometry.centroid
    )
    separations = [
        centres[first].distance(centres[second])
        for first, second in itertools.combinations(centres.index, 2)
    ]
    assert min(separations) >= 8_000.0


def test_planted_cases_are_all_in_the_most_recent_six_months(generated_project):
    truth_frame = pandas.read_csv(
        generated_project / "data/planted_truth/planted_clusters.csv", dtype=str
    )
    planted_identifiers = set(
        truth_frame[truth_frame["planted_cluster_number"].notna()]["case_identifier"]
    )
    case_frame = read_case_rows(generated_project)
    planted_dates = pandas.to_datetime(
        case_frame[case_frame["case_identifier"].isin(planted_identifiers)]["notified_date"]
    )
    assert planted_dates.min() >= pandas.Timestamp("2026-06-01")
    assert planted_dates.max() <= pandas.Timestamp("2026-11-30")


# --- deliberate problems -----------------------------------------------------------------------

def test_about_one_measure_value_in_twenty_is_empty(generated_project):
    indicator_frame = read_indicator_rows(generated_project)
    missing_share = indicator_frame["measure_value"].isna().mean()
    assert 0.04 <= missing_share <= 0.12


def test_five_villages_stop_reporting_for_the_last_six_months(generated_project):
    indicator_frame = read_indicator_rows(generated_project)
    recent_months = sorted(indicator_frame["reporting_month"].unique())[-6:]
    recent_rows = indicator_frame[
        indicator_frame["reporting_month"].isin(recent_months)
        & indicator_frame["measure_code"].isin(["PEOPLE_SCREENED", "CONFIRMED_CASES"])
    ]
    all_missing = recent_rows.groupby("village_code")["measure_value"].apply(
        lambda values: values.isna().all()
    )
    assert int(all_missing.sum()) == 5


def test_about_one_village_in_ten_has_out_of_date_values(generated_project):
    indicator_frame = read_indicator_rows(generated_project)
    reporting_month_end = pandas.to_datetime(
        indicator_frame["reporting_month"]
    ) + pandas.offsets.MonthEnd(0)
    age_in_days = (reporting_month_end - pandas.to_datetime(indicator_frame["as_of_date"])).dt.days
    stale_village_count = indicator_frame[age_in_days > 120]["village_code"].nunique()
    village_count = indicator_frame["village_code"].nunique()
    assert 0.05 <= stale_village_count / village_count <= 0.15


# --- repeatability -----------------------------------------------------------------------------

def test_the_same_seed_writes_the_same_files(prepared_reference_data):
    arguments = [
        "--months", "6", "--seed", "7", "--end-month", END_MONTH,
        "--project-root", str(prepared_reference_data),
    ]
    assert generator_main.main(arguments) == 0
    first_run = {
        path: open(path, encoding="utf-8").read()
        for path in sorted(
            glob.glob(str(prepared_reference_data / "data/source_drops/*_monthly/*.csv"))
        )
    }
    assert generator_main.main(arguments) == 0
    second_run = {
        path: open(path, encoding="utf-8").read()
        for path in sorted(
            glob.glob(str(prepared_reference_data / "data/source_drops/*_monthly/*.csv"))
        )
    }
    assert first_run == second_run


def test_a_different_seed_writes_different_files(prepared_reference_data):
    base_arguments = ["--months", "6", "--end-month", END_MONTH,
                      "--project-root", str(prepared_reference_data)]
    assert generator_main.main([*base_arguments, "--seed", "1"]) == 0
    first_cases = read_case_rows(prepared_reference_data)["case_identifier"].tolist()
    assert generator_main.main([*base_arguments, "--seed", "2"]) == 0
    second_cases = read_case_rows(prepared_reference_data)["case_identifier"].tolist()
    assert first_cases != second_cases


def test_a_shorter_run_leaves_no_files_from_a_longer_one(prepared_reference_data):
    base_arguments = ["--seed", "42", "--end-month", END_MONTH,
                      "--project-root", str(prepared_reference_data)]
    assert generator_main.main([*base_arguments, "--months", "12"]) == 0
    assert generator_main.main([*base_arguments, "--months", "4"]) == 0
    remaining = glob.glob(
        str(prepared_reference_data / "data/source_drops/indicators_monthly/*.csv")
    )
    assert len(remaining) == 4


# --- bad rows ----------------------------------------------------------------------------------

def test_bad_rows_are_written_only_when_asked_for(prepared_reference_data):
    arguments = [
        "--months", str(MONTH_COUNT), "--seed", "42", "--end-month", END_MONTH,
        "--project-root", str(prepared_reference_data), "--inject-bad-rows",
    ]
    assert generator_main.main(arguments) == 0

    indicator_paths = sorted(
        glob.glob(str(prepared_reference_data / "data/source_drops/indicators_monthly/*.csv"))
    )
    negative_values_found = False
    unknown_village_found = False
    duplicate_key_found = False
    missing_column_found = False
    known_village_codes = set(
        pandas.read_csv(
            prepared_reference_data / "data/source_drops/village_master/village_master.csv",
            dtype={"village_code": str},
        )["village_code"]
    )

    for path in indicator_paths:
        frame = pandas.read_csv(path, dtype=str)
        if "as_of_date" not in frame.columns:
            missing_column_found = True
            continue
        values = pandas.to_numeric(frame["measure_value"], errors="coerce")
        if (values < 0).any():
            negative_values_found = True
        if not set(frame["village_code"]).issubset(known_village_codes):
            unknown_village_found = True
        if frame.duplicated(subset=["village_code", "measure_code", "reporting_month"]).any():
            duplicate_key_found = True

    assert negative_values_found, "no negative measure value was written"
    assert unknown_village_found, "no unknown village code was written"
    assert duplicate_key_found, "no duplicate key was written"
    assert missing_column_found, "no file was written with a column missing"


def test_a_clean_run_has_none_of_those_problems(generated_project):
    known_village_codes = set(
        pandas.read_csv(
            generated_project / "data/source_drops/village_master/village_master.csv",
            dtype={"village_code": str},
        )["village_code"]
    )
    indicator_frame = read_indicator_rows(generated_project)
    values = pandas.to_numeric(indicator_frame["measure_value"], errors="coerce")
    assert not (values < 0).any()
    assert set(indicator_frame["village_code"]).issubset(known_village_codes)
    assert not indicator_frame.duplicated(
        subset=["village_code", "measure_code", "reporting_month"]
    ).any()


# --- helpers -----------------------------------------------------------------------------------

def test_random_points_land_inside_the_polygon_they_are_drawn_from():
    import numpy
    from shapely.geometry import box

    polygon = box(0, 0, 10, 10)
    points = random_points_in_polygon(polygon, 50, numpy.random.default_rng(0))
    assert len(points) == 50
    assert all(polygon.contains(point) for point in points)


def test_a_missing_reference_file_stops_the_generator(tmp_path, capsys):
    exit_code = generator_main.main(
        ["--months", "3", "--end-month", END_MONTH, "--project-root", str(tmp_path)]
    )
    assert exit_code == 1
    assert "does not exist" in capsys.readouterr().err
