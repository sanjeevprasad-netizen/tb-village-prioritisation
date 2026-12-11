"""Tests for the scoring rules in section 8.3."""

from __future__ import annotations

from datetime import date

import pandas
import pytest
from hypothesis import given, settings
from hypothesis import strategies as hypothesis_strategies

from tb_prioritisation.configuration import parse_scoring_configuration
from tb_prioritisation.scoring.risk_score import (
    INSUFFICIENT_DATA_BAND,
    score_all_villages,
    score_one_village,
)

REPORTING_MONTH = date(2026, 11, 1)
FRESH_AS_OF_DATE = date(2026, 11, 30)


def indicator_rows(values: dict[str, float | None], as_of_date=FRESH_AS_OF_DATE) -> pandas.DataFrame:
    """Build indicator rows from smoothed values. A value of None means the indicator is missing."""
    return pandas.DataFrame(
        [
            {
                "village_code": "V1",
                "indicator_code": code,
                "raw_value": value,
                "smoothed_value": value,
                "latest_as_of_date": as_of_date,
                "is_missing": value is None,
                "months_with_data": 0 if value is None else 12,
            }
            for code, value in values.items()
        ]
    )


def all_indicators(**overrides) -> dict[str, float | None]:
    values = {
        "TB_CONFIRMED_RATE": 0.5,
        "TB_SCREENING_COVERAGE": 25.0,
        "TB_PRESUMPTIVE_RATE": 8.0,
        "TB_CONTACT_EXPOSURE": 1.0,
        "ASHA_POPULATION_LOAD": 600.0,
        "FACILITY_DISTANCE_KM": 2.0,
    }
    values.update(overrides)
    return values


# --- risk fraction -------------------------------------------------------------------------------

def test_risk_fraction_at_below_and_above_both_reference_points(scoring_configuration):
    indicator = scoring_configuration.indicators["TB_CONFIRMED_RATE"]  # 0.5 to 4.0, higher is worse
    assert indicator.risk_fraction(0.2) == 0.0
    assert indicator.risk_fraction(0.5) == 0.0
    assert indicator.risk_fraction(2.25) == pytest.approx(0.5)
    assert indicator.risk_fraction(4.0) == 1.0
    assert indicator.risk_fraction(9.0) == 1.0


def test_risk_fraction_works_the_other_way_round_when_higher_is_better(scoring_configuration):
    indicator = scoring_configuration.indicators["TB_SCREENING_COVERAGE"]  # 25 down to 5
    assert indicator.higher_is_worse is False
    assert indicator.risk_fraction(30.0) == 0.0
    assert indicator.risk_fraction(25.0) == 0.0
    assert indicator.risk_fraction(15.0) == pytest.approx(0.5)
    assert indicator.risk_fraction(5.0) == 1.0
    assert indicator.risk_fraction(0.0) == 1.0


# --- score ---------------------------------------------------------------------------------------

def test_a_village_at_every_zero_risk_point_scores_zero(scoring_configuration):
    score = score_one_village("V1", indicator_rows(all_indicators()), REPORTING_MONTH, scoring_configuration)
    assert score.risk_score == 0.0
    assert score.risk_band == "LOW"
    assert score.data_coverage_fraction == 1.0


def test_a_village_at_every_full_risk_point_scores_one_hundred(scoring_configuration):
    worst = {
        "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": 5.0, "TB_PRESUMPTIVE_RATE": 25.0,
        "TB_CONTACT_EXPOSURE": 10.0, "ASHA_POPULATION_LOAD": 1400.0, "FACILITY_DISTANCE_KM": 10.0,
    }
    score = score_one_village("V1", indicator_rows(worst), REPORTING_MONTH, scoring_configuration)
    assert score.risk_score == 100.0
    assert score.risk_band == "CRITICAL"


@settings(max_examples=120, deadline=None)
@given(
    confirmed_rate=hypothesis_strategies.floats(0.0, 20.0),
    screening=hypothesis_strategies.floats(0.0, 100.0),
    presumptive=hypothesis_strategies.floats(0.0, 60.0),
    contact=hypothesis_strategies.floats(0.0, 100.0),
    asha_load=hypothesis_strategies.floats(0.0, 5000.0),
    distance=hypothesis_strategies.floats(0.0, 60.0),
)
def test_the_score_is_always_between_zero_and_one_hundred(
    scoring_configuration, confirmed_rate, screening, presumptive, contact, asha_load, distance
):
    values = {
        "TB_CONFIRMED_RATE": confirmed_rate, "TB_SCREENING_COVERAGE": screening,
        "TB_PRESUMPTIVE_RATE": presumptive, "TB_CONTACT_EXPOSURE": contact,
        "ASHA_POPULATION_LOAD": asha_load, "FACILITY_DISTANCE_KM": distance,
    }
    score = score_one_village("V1", indicator_rows(values), REPORTING_MONTH, scoring_configuration)
    assert 0.0 <= score.risk_score <= 100.0


@settings(max_examples=80, deadline=None)
@given(
    starting_value=hypothesis_strategies.floats(0.0, 10.0),
    increase=hypothesis_strategies.floats(0.0, 10.0),
)
def test_raising_a_higher_is_worse_indicator_never_lowers_the_score(
    scoring_configuration, starting_value, increase
):
    """A property that has to hold for the score to mean anything at all."""
    lower = score_one_village(
        "V1", indicator_rows(all_indicators(TB_CONFIRMED_RATE=starting_value)),
        REPORTING_MONTH, scoring_configuration,
    )
    higher = score_one_village(
        "V1", indicator_rows(all_indicators(TB_CONFIRMED_RATE=starting_value + increase)),
        REPORTING_MONTH, scoring_configuration,
    )
    assert higher.risk_score >= lower.risk_score


# --- missing data ---------------------------------------------------------------------------------

def test_missing_indicators_reweight_the_score_to_match_a_hand_calculation(scoring_configuration):
    """Confirmed rate at full risk, distance at full risk, everything else missing.

    Present weight is 30 + 10 = 40, both at risk fraction 1, so the score is 100 and coverage
    is 40/100 = 0.40.
    """
    values = {
        "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": None, "TB_PRESUMPTIVE_RATE": None,
        "TB_CONTACT_EXPOSURE": None, "ASHA_POPULATION_LOAD": None, "FACILITY_DISTANCE_KM": 10.0,
    }
    score = score_one_village("V1", indicator_rows(values), REPORTING_MONTH, scoring_configuration)
    assert score.data_coverage_fraction == pytest.approx(0.40)
    assert score.risk_score == 100.0


def test_half_risk_on_two_indicators_gives_fifty(scoring_configuration):
    values = {
        "TB_CONFIRMED_RATE": 2.25, "TB_SCREENING_COVERAGE": None, "TB_PRESUMPTIVE_RATE": None,
        "TB_CONTACT_EXPOSURE": None, "ASHA_POPULATION_LOAD": None, "FACILITY_DISTANCE_KM": 6.0,
    }
    score = score_one_village("V1", indicator_rows(values), REPORTING_MONTH, scoring_configuration)
    assert score.risk_score == pytest.approx(50.0, abs=0.01)


def test_coverage_below_the_floor_gives_insufficient_data_and_no_rank(scoring_configuration):
    values = all_indicators(
        TB_CONFIRMED_RATE=None, TB_SCREENING_COVERAGE=None, TB_CONTACT_EXPOSURE=None
    )  # leaves 15 + 10 + 10 = 35 of 100
    score = score_one_village("V1", indicator_rows(values), REPORTING_MONTH, scoring_configuration)
    assert score.data_coverage_fraction == pytest.approx(0.35)
    assert score.risk_band == INSUFFICIENT_DATA_BAND
    assert score.overall_rank is None
    assert score.rank_within_district is None


def test_insufficient_data_villages_still_keep_their_score(scoring_configuration):
    values = all_indicators(
        TB_CONFIRMED_RATE=None, TB_SCREENING_COVERAGE=None, TB_CONTACT_EXPOSURE=None,
        FACILITY_DISTANCE_KM=10.0,
    )
    score = score_one_village("V1", indicator_rows(values), REPORTING_MONTH, scoring_configuration)
    assert score.risk_band == INSUFFICIENT_DATA_BAND
    assert score.risk_score > 0


def test_coverage_exactly_at_the_floor_is_still_ranked(scoring_configuration):
    """0.60 is the floor and the rule is 'below', so a village sitting on it keeps its band."""
    values = all_indicators(TB_CONFIRMED_RATE=None, ASHA_POPULATION_LOAD=None)  # 60 of 100 left
    score = score_one_village("V1", indicator_rows(values), REPORTING_MONTH, scoring_configuration)
    assert score.data_coverage_fraction == pytest.approx(0.60)
    assert score.risk_band != INSUFFICIENT_DATA_BAND


# --- bands ----------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "score_value, expected_band",
    [
        (0.0, "LOW"), (29.99, "LOW"), (30.0, "MODERATE"), (54.99, "MODERATE"),
        (55.0, "HIGH"), (74.99, "HIGH"), (75.0, "CRITICAL"), (100.0, "CRITICAL"),
    ],
)
def test_band_boundaries(scoring_configuration, score_value, expected_band):
    assert scoring_configuration.band_for_score(score_value) == expected_band


# --- staleness ---------------------------------------------------------------------------------------

def test_the_stale_flag_turns_on_exactly_when_the_age_passes_the_limit(scoring_configuration):
    """max_age_days is 120 for the TB indicators, measured from the last day of the month."""
    from datetime import timedelta

    month_end = date(2026, 11, 30)
    just_inside = month_end - timedelta(days=120)
    just_outside = month_end - timedelta(days=121)

    inside_score = score_one_village(
        "V1", indicator_rows(all_indicators(), as_of_date=just_inside),
        REPORTING_MONTH, scoring_configuration,
    )
    outside_score = score_one_village(
        "V1", indicator_rows(all_indicators(), as_of_date=just_outside),
        REPORTING_MONTH, scoring_configuration,
    )
    assert "TB_CONFIRMED_RATE" not in inside_score.stale_indicator_codes
    assert "TB_CONFIRMED_RATE" in outside_score.stale_indicator_codes


def test_stale_values_still_count_towards_the_score(scoring_configuration):
    old_date = date(2025, 1, 1)
    score = score_one_village(
        "V1", indicator_rows(all_indicators(TB_CONFIRMED_RATE=4.0), as_of_date=old_date),
        REPORTING_MONTH, scoring_configuration,
    )
    assert score.has_stale_data is True
    assert score.risk_score > 0


# --- ranking ------------------------------------------------------------------------------------------

def village_frame(rows: list[dict]) -> pandas.DataFrame:
    return pandas.DataFrame(rows)


def many_village_indicator_frame(village_values: dict[str, dict]) -> pandas.DataFrame:
    frames = []
    for village_code, values in village_values.items():
        frame = indicator_rows(values)
        frame["village_code"] = village_code
        frames.append(frame)
    return pandas.concat(frames, ignore_index=True)


def test_villages_are_ranked_by_score_descending(scoring_configuration):
    indicator_frame = many_village_indicator_frame(
        {
            "V1": all_indicators(TB_CONFIRMED_RATE=4.0),
            "V2": all_indicators(TB_CONFIRMED_RATE=2.25),
            "V3": all_indicators(),
        }
    )
    villages = village_frame(
        [
            {"village_code": "V1", "population": 100, "district_name": "Ranchi"},
            {"village_code": "V2", "population": 100, "district_name": "Ranchi"},
            {"village_code": "V3", "population": 100, "district_name": "Ranchi"},
        ]
    )
    scores = score_all_villages(indicator_frame, villages, REPORTING_MONTH, scoring_configuration)
    by_code = {score.village_code: score for score in scores}
    assert by_code["V1"].overall_rank == 1
    assert by_code["V2"].overall_rank == 2
    assert by_code["V3"].overall_rank == 3


def test_a_tie_on_score_is_broken_by_population_then_code(scoring_configuration):
    identical = all_indicators(TB_CONFIRMED_RATE=4.0)
    indicator_frame = many_village_indicator_frame({"V1": identical, "V2": identical, "V3": identical})
    villages = village_frame(
        [
            {"village_code": "V1", "population": 100, "district_name": "Ranchi"},
            {"village_code": "V2", "population": 900, "district_name": "Ranchi"},
            {"village_code": "V3", "population": 900, "district_name": "Ranchi"},
        ]
    )
    scores = score_all_villages(indicator_frame, villages, REPORTING_MONTH, scoring_configuration)
    by_code = {score.village_code: score for score in scores}
    # Same score, so the larger villages come first, and V2 beats V3 on code.
    assert by_code["V2"].overall_rank == 1
    assert by_code["V3"].overall_rank == 2
    assert by_code["V1"].overall_rank == 3


def test_rank_within_district_is_counted_separately(scoring_configuration):
    indicator_frame = many_village_indicator_frame(
        {
            "V1": all_indicators(TB_CONFIRMED_RATE=4.0),
            "V2": all_indicators(TB_CONFIRMED_RATE=3.0),
            "V3": all_indicators(TB_CONFIRMED_RATE=2.0),
        }
    )
    villages = village_frame(
        [
            {"village_code": "V1", "population": 100, "district_name": "Ranchi"},
            {"village_code": "V2", "population": 100, "district_name": "Khunti"},
            {"village_code": "V3", "population": 100, "district_name": "Ranchi"},
        ]
    )
    scores = score_all_villages(indicator_frame, villages, REPORTING_MONTH, scoring_configuration)
    by_code = {score.village_code: score for score in scores}
    assert (by_code["V1"].overall_rank, by_code["V1"].rank_within_district) == (1, 1)
    assert (by_code["V2"].overall_rank, by_code["V2"].rank_within_district) == (2, 1)
    assert (by_code["V3"].overall_rank, by_code["V3"].rank_within_district) == (3, 2)


def test_insufficient_data_villages_are_left_out_of_the_ranking(scoring_configuration):
    indicator_frame = many_village_indicator_frame(
        {
            "V1": all_indicators(TB_CONFIRMED_RATE=4.0),
            "V2": all_indicators(
                TB_CONFIRMED_RATE=None, TB_SCREENING_COVERAGE=None, TB_CONTACT_EXPOSURE=None
            ),
        }
    )
    villages = village_frame(
        [
            {"village_code": "V1", "population": 100, "district_name": "Ranchi"},
            {"village_code": "V2", "population": 100, "district_name": "Ranchi"},
        ]
    )
    scores = score_all_villages(indicator_frame, villages, REPORTING_MONTH, scoring_configuration)
    by_code = {score.village_code: score for score in scores}
    assert by_code["V1"].overall_rank == 1
    assert by_code["V2"].overall_rank is None


# --- the weight change acceptance criterion -------------------------------------------------------------

CONFIGURATION_TEMPLATE = """
indicators:
  TB_CONFIRMED_RATE:
    label: "Confirmed TB rate"
    unit: "per 1,000 per year"
    weight: {confirmed_weight}
    zero_risk_at: 0.5
    full_risk_at: 4.0
    smooth: rate
    max_age_days: 120
  FACILITY_DISTANCE_KM:
    label: "Distance to nearest health facility"
    unit: "km"
    weight: {distance_weight}
    zero_risk_at: 2
    full_risk_at: 10
    smooth: none
    max_age_days: 365
smoothing:
  rate_prior_strength_thousand_people: 1.0
  proportion_prior_strength_people: 20
aggregation:
  window_months: 12
  minimum_months_with_data: 9
bands:
  LOW: 0
  MODERATE: 30
  HIGH: 55
  CRITICAL: 75
minimum_coverage: 0.60
explanation_levels:
  very_high: 0.75
  high: 0.50
  moderate: 0.25
"""


def test_changing_a_weight_in_the_configuration_changes_the_ranking():
    """The task acceptance criterion: weights are configuration, and configuration decides order."""
    indicator_frame = pandas.concat(
        [
            pandas.DataFrame(
                [
                    {"village_code": "HIGH_CASES", "indicator_code": "TB_CONFIRMED_RATE",
                     "raw_value": 4.0, "smoothed_value": 4.0, "latest_as_of_date": FRESH_AS_OF_DATE,
                     "is_missing": False},
                    {"village_code": "HIGH_CASES", "indicator_code": "FACILITY_DISTANCE_KM",
                     "raw_value": 2.0, "smoothed_value": 2.0, "latest_as_of_date": FRESH_AS_OF_DATE,
                     "is_missing": False},
                    {"village_code": "FAR_AWAY", "indicator_code": "TB_CONFIRMED_RATE",
                     "raw_value": 0.5, "smoothed_value": 0.5, "latest_as_of_date": FRESH_AS_OF_DATE,
                     "is_missing": False},
                    {"village_code": "FAR_AWAY", "indicator_code": "FACILITY_DISTANCE_KM",
                     "raw_value": 10.0, "smoothed_value": 10.0, "latest_as_of_date": FRESH_AS_OF_DATE,
                     "is_missing": False},
                ]
            )
        ],
        ignore_index=True,
    )
    villages = village_frame(
        [
            {"village_code": "HIGH_CASES", "population": 100, "district_name": "Ranchi"},
            {"village_code": "FAR_AWAY", "population": 100, "district_name": "Ranchi"},
        ]
    )

    cases_matter_more = parse_scoring_configuration(
        CONFIGURATION_TEMPLATE.format(confirmed_weight=30, distance_weight=10)
    )
    first_order = {
        score.village_code: score.overall_rank
        for score in score_all_villages(indicator_frame, villages, REPORTING_MONTH, cases_matter_more)
    }
    assert first_order["HIGH_CASES"] == 1

    distance_matters_more = parse_scoring_configuration(
        CONFIGURATION_TEMPLATE.format(confirmed_weight=10, distance_weight=30)
    )
    second_order = {
        score.village_code: score.overall_rank
        for score in score_all_villages(
            indicator_frame, villages, REPORTING_MONTH, distance_matters_more
        )
    }
    assert second_order["FAR_AWAY"] == 1
    assert first_order != second_order


def test_the_configuration_hash_changes_when_a_weight_changes():
    """A weight change has to trigger a rescore, which the pipeline detects through this hash."""
    first = parse_scoring_configuration(
        CONFIGURATION_TEMPLATE.format(confirmed_weight=30, distance_weight=10)
    )
    second = parse_scoring_configuration(
        CONFIGURATION_TEMPLATE.format(confirmed_weight=31, distance_weight=10)
    )
    assert first.configuration_hash != second.configuration_hash
