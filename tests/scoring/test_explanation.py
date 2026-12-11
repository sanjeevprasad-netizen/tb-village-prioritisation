"""Tests for the explanation text in section 8.4."""

from __future__ import annotations

import re
from datetime import date

import pandas
import pytest

from tb_prioritisation.scoring.risk_score import score_one_village

REPORTING_MONTH = date(2026, 11, 1)
FRESH_AS_OF_DATE = date(2026, 11, 30)


def indicator_rows(values: dict, as_of_dates: dict | None = None) -> pandas.DataFrame:
    as_of_dates = as_of_dates or {}
    return pandas.DataFrame(
        [
            {
                "village_code": "V1",
                "indicator_code": code,
                "raw_value": value,
                "smoothed_value": value,
                "latest_as_of_date": as_of_dates.get(code, FRESH_AS_OF_DATE),
                "is_missing": value is None,
            }
            for code, value in values.items()
        ]
    )


def explain(values: dict, scoring_configuration, as_of_dates: dict | None = None) -> str:
    score = score_one_village(
        "V1", indicator_rows(values, as_of_dates), REPORTING_MONTH, scoring_configuration
    )
    return score.explanation_text


def test_the_worked_example_from_the_specification(scoring_configuration):
    """The specification's example values, with the level words its thresholds actually give.

    Section 8.4's sample sentence reads "is low" for screening coverage of 9% and "is high" for a
    distance of 8.2 km. Those values sit at risk fractions of 0.80 and 0.775, and the configured
    threshold for "very high" is 0.75, so the configuration gives "very low" and "very high". The
    thresholds are the authority here, because they are the thing a person can change; the sample
    sentence is prose. The wording of the sentence is checked against the configuration, not
    against the sample.
    """
    text = explain(
        {
            "TB_CONFIRMED_RATE": 3.4,
            "TB_SCREENING_COVERAGE": 9.0,
            "TB_PRESUMPTIVE_RATE": 8.0,
            "TB_CONTACT_EXPOSURE": 1.0,
            "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 8.2,
        },
        scoring_configuration,
    )
    assert text.startswith(
        "Confirmed TB rate (3.4 per 1,000 per year) is very high "
        "compared with the state rate of about 1.8."
    )
    assert "Screening coverage (9% of population screened in 12 months) is very low." in text
    assert "Distance to nearest health facility (8.2 km) is very high." in text


def test_a_value_just_below_the_very_high_threshold_reads_as_high(scoring_configuration):
    """Risk fraction 0.70 for distance: zero at 2 km, full at 10 km, so 7.6 km."""
    text = explain(
        {
            "TB_CONFIRMED_RATE": 0.5, "TB_SCREENING_COVERAGE": 25.0, "TB_PRESUMPTIVE_RATE": 8.0,
            "TB_CONTACT_EXPOSURE": 1.0, "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 7.6,
        },
        scoring_configuration,
    )
    assert "Distance to nearest health facility (7.6 km) is high." in text


def test_a_percentage_unit_is_written_without_a_space(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": 0.5, "TB_SCREENING_COVERAGE": 9.0, "TB_PRESUMPTIVE_RATE": 8.0,
            "TB_CONTACT_EXPOSURE": 1.0, "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 2.0,
        },
        scoring_configuration,
    )
    assert "(9% of population" in text
    assert "(9 % of population" not in text


def test_the_three_largest_contributors_appear_in_order(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": 4.0,       # weight 30, fraction 1.0 -> 30 points
            "TB_SCREENING_COVERAGE": 5.0,   # weight 20, fraction 1.0 -> 20 points
            "TB_PRESUMPTIVE_RATE": 25.0,    # weight 15, fraction 1.0 -> 15 points
            "TB_CONTACT_EXPOSURE": 1.0,     # zero risk
            "ASHA_POPULATION_LOAD": 600.0,  # zero risk
            "FACILITY_DISTANCE_KM": 2.0,    # zero risk
        },
        scoring_configuration,
    )
    positions = [
        text.index("Confirmed TB rate"),
        text.index("Screening coverage"),
        text.index("Presumptive TB rate"),
    ]
    assert positions == sorted(positions)


def test_at_most_three_indicators_are_named(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": 5.0, "TB_PRESUMPTIVE_RATE": 25.0,
            "TB_CONTACT_EXPOSURE": 10.0, "ASHA_POPULATION_LOAD": 1400.0,
            "FACILITY_DISTANCE_KM": 10.0,
        },
        scoring_configuration,
    )
    # Confirmed rate (30), screening (20) and presumptive (15) are the three largest. Contact
    # exposure also scores 15, and loses the tie to presumptive on configuration order.
    assert "People per ASHA" not in text
    assert "Distance to nearest health facility" not in text
    assert "Contact with a TB patient" not in text


def test_the_explanation_never_mentions_points_or_weights(scoring_configuration):
    """A sentence about weights invites an argument about the weights, not about the village."""
    text = explain(
        {
            "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": 5.0, "TB_PRESUMPTIVE_RATE": 25.0,
            "TB_CONTACT_EXPOSURE": 10.0, "ASHA_POPULATION_LOAD": 1400.0,
            "FACILITY_DISTANCE_KM": 10.0,
        },
        scoring_configuration,
    )
    for forbidden_word in ("point", "weight", "score", "contribution"):
        assert not re.search(forbidden_word, text, re.IGNORECASE), f"'{forbidden_word}' in: {text}"


def test_a_village_with_nothing_raised_says_so(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": 0.5, "TB_SCREENING_COVERAGE": 25.0, "TB_PRESUMPTIVE_RATE": 8.0,
            "TB_CONTACT_EXPOSURE": 1.0, "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 2.0,
        },
        scoring_configuration,
    )
    assert text == "No indicator is above its low-risk level."


def test_missing_indicators_are_counted_in_the_text(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": None, "TB_PRESUMPTIVE_RATE": 25.0,
            "TB_CONTACT_EXPOSURE": 1.0, "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 2.0,
        },
        scoring_configuration,
    )
    assert "Based on 5 of 6 indicators." in text


def test_an_insufficient_data_village_says_so_first(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": None, "TB_SCREENING_COVERAGE": None, "TB_PRESUMPTIVE_RATE": None,
            "TB_CONTACT_EXPOSURE": None, "ASHA_POPULATION_LOAD": 1400.0,
            "FACILITY_DISTANCE_KM": 10.0,
        },
        scoring_configuration,
    )
    assert text.startswith("Too little data to rank this village.")


def test_stale_indicators_are_named_at_the_end(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": 25.0, "TB_PRESUMPTIVE_RATE": 8.0,
            "TB_CONTACT_EXPOSURE": 1.0, "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 2.0,
        },
        scoring_configuration,
        as_of_dates={"TB_CONFIRMED_RATE": date(2025, 1, 1)},
    )
    assert text.endswith("Some data is out of date: Confirmed TB rate.")


def test_a_screening_indicator_uses_the_low_wording_not_the_high_wording(scoring_configuration):
    """Screening coverage is the one indicator where a big number is good."""
    text = explain(
        {
            "TB_CONFIRMED_RATE": 0.5, "TB_SCREENING_COVERAGE": 5.0, "TB_PRESUMPTIVE_RATE": 8.0,
            "TB_CONTACT_EXPOSURE": 1.0, "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 2.0,
        },
        scoring_configuration,
    )
    assert "is very low" in text
    assert "is very high" not in text


def test_the_reference_text_is_added_only_where_the_configuration_gives_one(scoring_configuration):
    text = explain(
        {
            "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": 25.0, "TB_PRESUMPTIVE_RATE": 8.0,
            "TB_CONTACT_EXPOSURE": 10.0, "ASHA_POPULATION_LOAD": 600.0,
            "FACILITY_DISTANCE_KM": 10.0,
        },
        scoring_configuration,
    )
    assert "compared with the state rate of about 1.8" in text
    # Facility distance has no reference_text, so its sentence simply ends.
    assert "Distance to nearest health facility (10 km) is very high." in text


def test_the_top_factors_match_the_sentences(scoring_configuration):
    """The stored top factors and the text come from the same rows, so they cannot disagree."""
    score = score_one_village(
        "V1",
        indicator_rows(
            {
                "TB_CONFIRMED_RATE": 4.0, "TB_SCREENING_COVERAGE": 5.0,
                "TB_PRESUMPTIVE_RATE": 25.0, "TB_CONTACT_EXPOSURE": 1.0,
                "ASHA_POPULATION_LOAD": 600.0, "FACILITY_DISTANCE_KM": 2.0,
            }
        ),
        REPORTING_MONTH,
        scoring_configuration,
    )
    assert [factor["code"] for factor in score.top_factors] == [
        "TB_CONFIRMED_RATE", "TB_SCREENING_COVERAGE", "TB_PRESUMPTIVE_RATE",
    ]
    for factor in score.top_factors:
        assert factor["label"] in score.explanation_text
