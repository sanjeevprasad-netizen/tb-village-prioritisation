"""Tests for sections 8.1 and 8.2: the twelve-month window, and smoothing."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas
import pytest

from tb_prioritisation.configuration import load_scoring_configuration
from tb_prioritisation.indicators.calculation import build_indicator_values, window_months
from tb_prioritisation.indicators.smoothing import smooth_proportion, smooth_rate

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTING_MONTH = date(2026, 11, 1)


@pytest.fixture(scope="module")
def configuration():
    return load_scoring_configuration(PROJECT_ROOT)


def measure_rows(
    village_code: str,
    measure_code: str,
    months: list[date],
    value: float,
    as_of_date: date = date(2026, 11, 30),
) -> list[dict]:
    return [
        {
            "village_code": village_code,
            "measure_code": measure_code,
            "reporting_month": month,
            "measure_value": value,
            "as_of_date": as_of_date,
        }
        for month in months
    ]


def full_window() -> list[date]:
    return window_months(REPORTING_MONTH, 12)


def village_frame(rows: list[dict]) -> pandas.DataFrame:
    return pandas.DataFrame(rows)


# --- the worked examples from section 8.2 ---------------------------------------------------------

def test_the_first_worked_smoothing_example():
    """Block rate 1.8, m = 1. A village of 60 people with 1 case gives 2.64."""
    assert smooth_rate(
        numerator=1.0, denominator_in_thousands=0.06, block_rate=1.8, prior_strength=1.0
    ) == pytest.approx(2.64, abs=0.01)


def test_the_second_worked_smoothing_example():
    """A village of 3,000 with 8 cases gives 2.45."""
    assert smooth_rate(
        numerator=8.0, denominator_in_thousands=3.0, block_rate=1.8, prior_strength=1.0
    ) == pytest.approx(2.45, abs=0.01)


def test_smoothing_moves_a_small_village_far_and_a_large_village_barely():
    """The point of smoothing: the same raw rate means different things at different sizes."""
    tiny_raw = 1.0 / 0.06  # 16.7 per 1,000
    large_raw = 8.0 / 3.0  # 2.67 per 1,000
    tiny_smoothed = smooth_rate(1.0, 0.06, 1.8, 1.0)
    large_smoothed = smooth_rate(8.0, 3.0, 1.8, 1.0)

    assert abs(tiny_smoothed - tiny_raw) > 13.0
    assert abs(large_smoothed - large_raw) < 0.3


def test_the_proportion_formula_returns_a_percentage():
    # 10 contacts from 100 screened, block proportion 0.05, prior 20 people.
    expected = 100.0 * (10 + 20 * 0.05) / (100 + 20)
    assert smooth_proportion(10.0, 100.0, 0.05, 20.0) == pytest.approx(expected)


# --- the window ------------------------------------------------------------------------------------

def test_the_window_is_the_twelve_months_ending_at_the_reporting_month():
    months = window_months(date(2026, 11, 1), 12)
    assert len(months) == 12
    assert months[0] == date(2025, 12, 1)
    assert months[-1] == date(2026, 11, 1)


def test_the_window_crosses_a_year_boundary_correctly():
    months = window_months(date(2026, 2, 1), 3)
    assert months == [date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)]


def test_an_indicator_with_a_full_window_is_not_missing(configuration):
    months = full_window()
    measures = pandas.DataFrame(measure_rows("V1", "CONFIRMED_CASES", months, 1.0))
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "TB_CONFIRMED_RATE"].iloc[0]
    assert row["is_missing"] is False or row["is_missing"] == False  # noqa: E712
    assert row["months_with_data"] == 12
    assert row["raw_value"] == pytest.approx(12.0)  # 12 cases per 1,000 people


def test_fewer_than_nine_months_makes_the_indicator_missing(configuration):
    months = full_window()[:8]
    measures = pandas.DataFrame(measure_rows("V1", "CONFIRMED_CASES", months, 1.0))
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "TB_CONFIRMED_RATE"].iloc[0]
    assert bool(row["is_missing"]) is True
    assert row["months_with_data"] == 8


def test_nine_to_eleven_months_are_scaled_up_to_a_full_year(configuration):
    """Nine months with one case each is twelve cases a year, not nine."""
    months = full_window()[:9]
    measures = pandas.DataFrame(measure_rows("V1", "CONFIRMED_CASES", months, 1.0))
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "TB_CONFIRMED_RATE"].iloc[0]
    assert bool(row["is_missing"]) is False
    assert row["numerator"] == pytest.approx(12.0)
    assert row["raw_value"] == pytest.approx(12.0)


def test_a_month_with_a_null_value_does_not_count_as_having_data(configuration):
    months = full_window()
    rows = measure_rows("V1", "CONFIRMED_CASES", months, 1.0)
    for row in rows[:4]:
        row["measure_value"] = None
    measures = pandas.DataFrame(rows)
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "TB_CONFIRMED_RATE"].iloc[0]
    assert row["months_with_data"] == 8
    assert bool(row["is_missing"]) is True


def test_a_zero_denominator_makes_the_indicator_missing(configuration):
    """No ASHA workers reported means people-per-ASHA cannot be computed."""
    months = full_window()
    measures = pandas.DataFrame(measure_rows("V1", "ASHA_WORKER_COUNT", months, 0.0))
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "ASHA_POPULATION_LOAD"].iloc[0]
    assert bool(row["is_missing"]) is True


def test_contact_exposure_needs_both_of_its_measures_in_the_same_month(configuration):
    """A month with contacts but no screening total cannot contribute to a proportion."""
    months = full_window()
    rows = measure_rows("V1", "SCREENED_CONTACTS", months, 5.0)
    rows += measure_rows("V1", "PEOPLE_SCREENED", months[:6], 100.0)
    measures = pandas.DataFrame(rows)
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "TB_CONTACT_EXPOSURE"].iloc[0]
    assert row["months_with_data"] == 6
    assert bool(row["is_missing"]) is True


def test_contact_exposure_is_not_scaled_up_because_both_sides_shrink_together(configuration):
    """Ten months of 5 contacts from 100 screened is still 5%, not 6%."""
    months = full_window()[:10]
    rows = measure_rows("V1", "SCREENED_CONTACTS", months, 5.0)
    rows += measure_rows("V1", "PEOPLE_SCREENED", months, 100.0)
    measures = pandas.DataFrame(rows)
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 100000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "TB_CONTACT_EXPOSURE"].iloc[0]
    assert row["raw_value"] == pytest.approx(5.0)


def test_facility_distance_comes_from_the_village_not_the_monthly_measures(configuration):
    measures = pandas.DataFrame(
        measure_rows("V1", "CONFIRMED_CASES", full_window(), 1.0)
    )
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 8.2}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "FACILITY_DISTANCE_KM"].iloc[0]
    assert bool(row["is_missing"]) is False
    assert row["raw_value"] == pytest.approx(8.2)


def test_asha_load_uses_the_most_recent_count(configuration):
    months = full_window()
    rows = measure_rows("V1", "ASHA_WORKER_COUNT", months[:-1], 1.0)
    rows += measure_rows("V1", "ASHA_WORKER_COUNT", months[-1:], 2.0)
    measures = pandas.DataFrame(rows)
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 3.0}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "ASHA_POPULATION_LOAD"].iloc[0]
    assert row["raw_value"] == pytest.approx(500.0)  # 1000 people, 2 workers


# --- block reference ---------------------------------------------------------------------------------

def test_the_block_level_is_the_block_total_over_the_block_total(configuration):
    months = full_window()
    rows = measure_rows("SMALL", "CONFIRMED_CASES", months, 1.0 / 12.0)
    rows += measure_rows("LARGE", "CONFIRMED_CASES", months, 8.0 / 12.0)
    measures = pandas.DataFrame(rows)
    villages = village_frame(
        [
            {"village_code": "SMALL", "block_code": "B1", "population": 60,
             "facility_distance_kilometres": 3.0},
            {"village_code": "LARGE", "block_code": "B1", "population": 3000,
             "facility_distance_kilometres": 3.0},
        ]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    confirmed = frame[frame["indicator_code"] == "TB_CONFIRMED_RATE"]
    # Block total: 9 cases over 3.06 thousand people.
    expected_block_rate = 9.0 / 3.06
    assert confirmed["block_reference_value"].iloc[0] == pytest.approx(expected_block_rate, rel=1e-6)

    small_row = confirmed[confirmed["village_code"] == "SMALL"].iloc[0]
    large_row = confirmed[confirmed["village_code"] == "LARGE"].iloc[0]
    # The small village is pulled a long way towards the block; the large one hardly moves.
    assert small_row["smoothed_value"] < small_row["raw_value"] / 2
    assert large_row["smoothed_value"] == pytest.approx(large_row["raw_value"], rel=0.25)


def test_a_village_with_no_data_does_not_drag_its_block_down(configuration):
    months = full_window()
    rows = measure_rows("REPORTING", "CONFIRMED_CASES", months, 1.0)
    measures = pandas.DataFrame(rows)
    villages = village_frame(
        [
            {"village_code": "REPORTING", "block_code": "B1", "population": 1000,
             "facility_distance_kilometres": 3.0},
            {"village_code": "SILENT", "block_code": "B1", "population": 1000,
             "facility_distance_kilometres": 3.0},
        ]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    confirmed = frame[frame["indicator_code"] == "TB_CONFIRMED_RATE"]
    assert confirmed["block_reference_value"].iloc[0] == pytest.approx(12.0)


def test_an_indicator_that_is_not_smoothed_keeps_its_raw_value(configuration):
    measures = pandas.DataFrame(measure_rows("V1", "CONFIRMED_CASES", full_window(), 1.0))
    villages = village_frame(
        [{"village_code": "V1", "block_code": "B1", "population": 1000,
          "facility_distance_kilometres": 8.2}]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    row = frame[frame["indicator_code"] == "FACILITY_DISTANCE_KM"].iloc[0]
    assert row["smoothed_value"] == pytest.approx(row["raw_value"])


def test_every_village_gets_a_row_for_every_indicator(configuration):
    measures = pandas.DataFrame(measure_rows("V1", "CONFIRMED_CASES", full_window(), 1.0))
    villages = village_frame(
        [
            {"village_code": "V1", "block_code": "B1", "population": 1000,
             "facility_distance_kilometres": 3.0},
            {"village_code": "V2", "block_code": "B1", "population": 2000,
             "facility_distance_kilometres": 5.0},
        ]
    )
    frame = build_indicator_values(measures, villages, REPORTING_MONTH, configuration)
    assert len(frame) == 2 * len(configuration.indicator_codes)
