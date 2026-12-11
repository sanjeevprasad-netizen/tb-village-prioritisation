"""One test per validation rule from specification section 10."""

from __future__ import annotations

from datetime import date

import pandas
import pytest

from tb_prioritisation.ingestion.validation import (
    FileLevelRejection,
    apply_circuit_breaker,
    find_measure_warnings,
    validate_case_rows,
    validate_measure_rows,
    validate_village_rows,
)

TODAY = date(2026, 12, 10)
KNOWN_VILLAGE_CODES = {"373367", "373368"}


def measure_row(**overrides) -> dict:
    row = {
        "village_code": "373367",
        "reporting_month": "2026-11-01",
        "measure_code": "PEOPLE_SCREENED",
        "measure_value": "120",
        "as_of_date": "2026-11-30",
    }
    row.update(overrides)
    return row


def measure_frame(rows: list[dict]) -> pandas.DataFrame:
    return pandas.DataFrame(rows)


def rule_names(outcome) -> list[str]:
    return [rejected.failed_rule_name for rejected in outcome.rejected_rows]


# --- measures: each reject rule -----------------------------------------------------------------

def test_a_good_row_is_kept():
    outcome = validate_measure_rows(measure_frame([measure_row()]), KNOWN_VILLAGE_CODES, TODAY)
    assert len(outcome.valid_rows) == 1
    assert outcome.rejected_count == 0


def test_an_unknown_village_code_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(village_code="999999")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["VILLAGE_CODE_NOT_KNOWN"]
    assert outcome.valid_rows.empty


def test_an_unknown_measure_code_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(measure_code="SOMETHING_ELSE")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["MEASURE_CODE_NOT_KNOWN"]


def test_a_value_that_is_not_a_number_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(measure_value="about forty")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["MEASURE_VALUE_NOT_A_NUMBER"]


def test_a_negative_value_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(measure_value="-5")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["MEASURE_VALUE_NEGATIVE"]


def test_an_empty_value_is_kept_because_it_means_not_reported():
    """An empty value is the source saying it has nothing, which is different from bad data."""
    outcome = validate_measure_rows(
        measure_frame([measure_row(measure_value="")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert outcome.rejected_count == 0
    assert len(outcome.valid_rows) == 1


def test_a_reporting_month_that_is_not_the_first_of_a_month_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(reporting_month="2026-11-15")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["REPORTING_MONTH_NOT_FIRST_OF_MONTH"]


def test_a_reporting_month_in_the_future_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(reporting_month="2027-06-01")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["REPORTING_MONTH_IN_FUTURE"]


def test_a_missing_as_of_date_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(as_of_date="")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["AS_OF_DATE_MISSING"]


def test_an_as_of_date_in_the_future_is_rejected():
    outcome = validate_measure_rows(
        measure_frame([measure_row(as_of_date="2027-01-01")]), KNOWN_VILLAGE_CODES, TODAY
    )
    assert rule_names(outcome) == ["AS_OF_DATE_IN_FUTURE"]


def test_every_copy_of_a_duplicate_key_is_rejected():
    """With two values for one key there is no way to tell which the source meant, so both go."""
    rows = [measure_row(measure_value="10"), measure_row(measure_value="20")]
    outcome = validate_measure_rows(measure_frame(rows), KNOWN_VILLAGE_CODES, TODAY)
    assert rule_names(outcome) == ["DUPLICATE_KEY_WITHIN_FILE"] * 2
    assert outcome.valid_rows.empty


def test_good_rows_in_the_same_file_still_load():
    rows = [measure_row(), measure_row(village_code="999999"), measure_row(measure_code="CONFIRMED_CASES")]
    outcome = validate_measure_rows(measure_frame(rows), KNOWN_VILLAGE_CODES, TODAY)
    assert len(outcome.valid_rows) == 2
    assert outcome.rejected_count == 1


def test_the_rejected_row_carries_its_rule_and_its_original_values():
    outcome = validate_measure_rows(
        measure_frame([measure_row(measure_value="-5")]), KNOWN_VILLAGE_CODES, TODAY
    )
    rejected = outcome.rejected_rows[0]
    assert rejected.failed_rule_name == "MEASURE_VALUE_NEGATIVE"
    assert "-5" in rejected.failure_detail
    assert rejected.original_row["measure_value"] == "-5"
    assert rejected.natural_key == "373367|PEOPLE_SCREENED|2026-11-01"
    assert rejected.source_row_number == 2


# --- file level ---------------------------------------------------------------------------------

def test_a_file_missing_a_column_is_rejected_whole():
    frame = measure_frame([measure_row()]).drop(columns=["as_of_date"])
    with pytest.raises(FileLevelRejection, match="as_of_date"):
        validate_measure_rows(frame, KNOWN_VILLAGE_CODES, TODAY)


def test_a_file_with_no_data_rows_is_rejected_whole():
    frame = pandas.DataFrame(
        columns=["village_code", "reporting_month", "measure_code", "measure_value", "as_of_date"]
    )
    with pytest.raises(FileLevelRejection, match="no data rows"):
        validate_measure_rows(frame, KNOWN_VILLAGE_CODES, TODAY)


def distinct_rows(count: int, **overrides) -> list[dict]:
    """Rows that differ by month, so they are not duplicates of one another."""
    return [
        measure_row(reporting_month=f"2026-{month:02d}-01", **overrides)
        for month in range(1, count + 1)
    ]


def test_the_circuit_breaker_fires_above_the_limit():
    rows = distinct_rows(2, village_code="999999") + distinct_rows(8)[2:] + distinct_rows(2)
    outcome = validate_measure_rows(measure_frame(rows), KNOWN_VILLAGE_CODES, TODAY)
    assert outcome.rejected_count == 2
    with pytest.raises(FileLevelRejection, match="too many rejected rows"):
        apply_circuit_breaker(outcome, total_row_count=len(rows), maximum_rejected_share=0.10)


def test_the_circuit_breaker_stays_quiet_at_or_below_the_limit():
    rows = distinct_rows(1, village_code="999999") + distinct_rows(10)[1:]
    outcome = validate_measure_rows(measure_frame(rows), KNOWN_VILLAGE_CODES, TODAY)
    assert outcome.rejected_count == 1
    apply_circuit_breaker(outcome, total_row_count=10, maximum_rejected_share=0.10)


# --- cases ---------------------------------------------------------------------------------------

def locator_accepting_everything(longitude, latitude):
    return "373367"


def locator_rejecting_everything(longitude, latitude):
    return None


def case_row(**overrides) -> dict:
    row = {
        "case_identifier": "11111111-1111-1111-1111-111111111111",
        "notified_date": "2026-11-05",
        "latitude": "23.4",
        "longitude": "85.4",
    }
    row.update(overrides)
    return row


def test_a_good_case_is_kept_and_given_its_village():
    outcome = validate_case_rows(
        pandas.DataFrame([case_row()]), locator_accepting_everything, TODAY
    )
    assert len(outcome.valid_rows) == 1
    assert outcome.valid_rows.iloc[0]["village_code"] == "373367"


def test_a_case_with_no_identifier_is_rejected():
    outcome = validate_case_rows(
        pandas.DataFrame([case_row(case_identifier="")]), locator_accepting_everything, TODAY
    )
    assert rule_names(outcome) == ["CASE_IDENTIFIER_MISSING"]


def test_a_duplicated_case_identifier_is_rejected():
    outcome = validate_case_rows(
        pandas.DataFrame([case_row(), case_row()]), locator_accepting_everything, TODAY
    )
    assert rule_names(outcome) == ["CASE_IDENTIFIER_DUPLICATED_IN_FILE"] * 2


def test_a_case_with_a_location_that_is_not_a_number_is_rejected():
    outcome = validate_case_rows(
        pandas.DataFrame([case_row(latitude="north")]), locator_accepting_everything, TODAY
    )
    assert rule_names(outcome) == ["CASE_LOCATION_NOT_A_NUMBER"]


def test_a_case_outside_every_village_is_rejected():
    outcome = validate_case_rows(
        pandas.DataFrame([case_row()]), locator_rejecting_everything, TODAY
    )
    assert rule_names(outcome) == ["CASE_OUTSIDE_EVERY_VILLAGE"]


def test_a_case_with_an_invalid_date_is_rejected():
    outcome = validate_case_rows(
        pandas.DataFrame([case_row(notified_date="not a date")]),
        locator_accepting_everything,
        TODAY,
    )
    assert rule_names(outcome) == ["NOTIFIED_DATE_NOT_A_DATE"]


def test_a_case_notified_in_the_future_is_rejected():
    outcome = validate_case_rows(
        pandas.DataFrame([case_row(notified_date="2027-01-01")]),
        locator_accepting_everything,
        TODAY,
    )
    assert rule_names(outcome) == ["NOTIFIED_DATE_IN_FUTURE"]


# --- villages -------------------------------------------------------------------------------------

def village_row(**overrides) -> dict:
    row = {
        "village_code": "373367",
        "village_name": "Sarle",
        "population": "2011",
        "latitude": "23.4",
        "longitude": "85.4",
    }
    row.update(overrides)
    return row


def test_a_village_with_no_population_is_rejected():
    outcome = validate_village_rows(pandas.DataFrame([village_row(population="")]))
    assert rule_names(outcome) == ["POPULATION_MISSING"]


def test_a_village_with_a_population_of_zero_is_rejected():
    outcome = validate_village_rows(pandas.DataFrame([village_row(population="0")]))
    assert rule_names(outcome) == ["POPULATION_NOT_POSITIVE"]


def test_a_village_with_a_population_is_kept():
    outcome = validate_village_rows(pandas.DataFrame([village_row()]))
    assert len(outcome.valid_rows) == 1


# --- warnings ---------------------------------------------------------------------------------------

def test_screening_more_people_than_live_there_raises_a_warning():
    valid_rows = measure_frame([measure_row(measure_value="5000")])
    warnings = find_measure_warnings(valid_rows, {"373367": 2011.0}, {}, {})
    assert [warning.rule_name for warning in warnings] == ["SCREENED_MORE_THAN_POPULATION"]


def test_more_contacts_than_people_screened_raises_a_warning():
    valid_rows = measure_frame(
        [
            measure_row(measure_code="PEOPLE_SCREENED", measure_value="100"),
            measure_row(measure_code="SCREENED_CONTACTS", measure_value="150"),
        ]
    )
    warnings = find_measure_warnings(valid_rows, {"373367": 2011.0}, {}, {})
    assert "CONTACTS_MORE_THAN_SCREENED" in [warning.rule_name for warning in warnings]


def test_confirmed_cases_disagreeing_with_the_case_file_raises_a_warning():
    valid_rows = measure_frame([measure_row(measure_code="CONFIRMED_CASES", measure_value="7")])
    warnings = find_measure_warnings(
        valid_rows, {"373367": 2011.0}, {("373367", "2026-11-01"): 3}, {}
    )
    assert "CONFIRMED_CASES_DISAGREE_WITH_CASE_FILE" in [w.rule_name for w in warnings]


def test_confirmed_cases_agreeing_with_the_case_file_raises_nothing():
    valid_rows = measure_frame([measure_row(measure_code="CONFIRMED_CASES", measure_value="3")])
    warnings = find_measure_warnings(
        valid_rows, {"373367": 2011.0}, {("373367", "2026-11-01"): 3}, {}
    )
    assert warnings == []


def test_a_value_far_above_the_recent_average_raises_a_warning():
    valid_rows = measure_frame([measure_row(measure_value="600")])
    warnings = find_measure_warnings(
        valid_rows, {"373367": 100000.0}, {}, {("373367", "PEOPLE_SCREENED"): 100.0}
    )
    assert "VALUE_FAR_ABOVE_RECENT_AVERAGE" in [warning.rule_name for warning in warnings]


def test_a_value_within_five_times_the_average_raises_nothing():
    valid_rows = measure_frame([measure_row(measure_value="400")])
    warnings = find_measure_warnings(
        valid_rows, {"373367": 100000.0}, {}, {("373367", "PEOPLE_SCREENED"): 100.0}
    )
    assert warnings == []


# --- warnings load the row, they do not reject it ---------------------------------------------------

def test_a_warning_does_not_stop_the_row_loading():
    frame = measure_frame([measure_row(measure_value="5000")])
    outcome = validate_measure_rows(frame, KNOWN_VILLAGE_CODES, TODAY)
    assert len(outcome.valid_rows) == 1
    assert outcome.rejected_count == 0


def test_a_warning_carries_the_rule_and_a_readable_detail():
    """Warnings are stored, so each needs to say what it saw without opening the file."""
    valid_rows = measure_frame([measure_row(measure_value="5000")])
    warnings = find_measure_warnings(valid_rows, {"373367": 2011.0}, {}, {})
    warning = warnings[0]
    assert warning.rule_name == "SCREENED_MORE_THAN_POPULATION"
    assert "5000" in warning.detail and "2011" in warning.detail
    assert warning.natural_key == "373367|PEOPLE_SCREENED|2026-11-01"


def test_small_counts_make_the_five_times_average_rule_fire_easily():
    """Recorded on purpose: with counts of 0, 1 and 2 a single extra case is 'five times' more.

    The rule is specified without a floor, so it is implemented without one. The warning is
    informational and never stops a row loading, but the count it produces has to be read with
    this in mind.
    """
    valid_rows = measure_frame([measure_row(measure_code="CONFIRMED_CASES", measure_value="3")])
    warnings = find_measure_warnings(
        valid_rows, {"373367": 2011.0}, {("373367", "2026-11-01"): 3},
        {("373367", "CONFIRMED_CASES"): 0.4},
    )
    assert [w.rule_name for w in warnings] == ["VALUE_FAR_ABOVE_RECENT_AVERAGE"]
