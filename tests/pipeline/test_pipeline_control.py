"""Tests for the decisions the pipeline makes, using a stand-in for the database.

`decide_load_mode` is where a wrong answer is expensive and invisible: skipping a run that should
have happened leaves last month's map up with nobody told, and a full reload that was not needed
costs time but nothing else. The stand-in connection answers scripted queries so each branch can
be driven directly.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tb_prioritisation.configuration import parse_scoring_configuration
from tb_prioritisation.evaluation.checks import CheckResult, failed_error_checks
from tb_prioritisation.pipeline_control import FULL, INCREMENTAL, SKIPPED, decide_load_mode

PROJECT_ROOT = Path(__file__).resolve().parents[2]

MINIMAL_CONFIGURATION = """
indicators:
  TB_CONFIRMED_RATE:
    label: "Confirmed TB rate"
    unit: "per 1,000 per year"
    weight: {weight}
    zero_risk_at: 0.5
    full_risk_at: 4.0
    smooth: rate
    max_age_days: 120
smoothing:
  rate_prior_strength_thousand_people: 1.0
  proportion_prior_strength_people: 20
aggregation:
  window_months: 12
  minimum_months_with_data: 9
bands: {{LOW: 0, MODERATE: 30, HIGH: 55, CRITICAL: 75}}
minimum_coverage: 0.60
explanation_levels: {{very_high: 0.75, high: 0.50, moderate: 0.25}}
"""


class StubCursor:
    """Answers each query with the next scripted result."""

    def __init__(self, answers: dict):
        self._answers = answers
        self._last: list = []

    def execute(self, statement, parameters=()):
        text = " ".join(statement.split()).lower()
        for fragment, answer in self._answers.items():
            if fragment in text:
                self._last = answer
                return
        self._last = []

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchall(self):
        return self._last

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        return False


class StubConnection:
    def __init__(self, answers: dict):
        self._answers = answers

    def cursor(self):
        return StubCursor(self._answers)

    def commit(self):
        pass

    def rollback(self):
        pass


def build_source_folder(tmp_path: Path, file_names: list[str]) -> Path:
    source_drop_folder = tmp_path / "source_drops"
    for folder in ("village_master", "health_facilities", "indicators_monthly", "cases_monthly"):
        (source_drop_folder / folder).mkdir(parents=True, exist_ok=True)
    for file_name in file_names:
        folder = "indicators_monthly" if file_name.startswith("indicators") else "cases_monthly"
        (source_drop_folder / folder / file_name).write_text("village_code\n1\n")
    return source_drop_folder


def answers(
    *, already_loaded: list | None = None, published_run: list | None = None,
    configuration_stored: list | None = None, configuration_published: list | None = None,
    latest_month: list | None = None,
) -> dict:
    return {
        "from operations.file_load_log": already_loaded or [],
        "from gold.current_published_run": published_run or [],
        "from operations.configuration_version": configuration_stored or [],
        "from operations.pipeline_run as run": configuration_published or [],
        "max(reporting_month) from silver.village_measure_monthly": latest_month or [(None,)],
    }


# --- the load mode decision ---------------------------------------------------------------------

def test_a_first_run_with_nothing_published_does_a_full_load(tmp_path):
    source_folder = build_source_folder(tmp_path, ["indicators_2026_11.csv"])
    decision = decide_load_mode(
        StubConnection(answers(published_run=[])), PROJECT_ROOT, source_folder
    )
    assert decision.load_mode == FULL
    assert "nothing has been published" in decision.reason
    assert decision.should_run


def test_new_files_with_an_unchanged_configuration_do_an_incremental_load(tmp_path):
    source_folder = build_source_folder(tmp_path, ["indicators_2026_11.csv"])
    decision = decide_load_mode(
        StubConnection(
            answers(
                published_run=[(5,)],
                configuration_stored=[(3,)],
                configuration_published=[(1,)],
                latest_month=[(date(2026, 11, 1),)],
            )
        ),
        PROJECT_ROOT,
        source_folder,
    )
    assert decision.load_mode == INCREMENTAL
    assert decision.new_file_count == 1


def test_nothing_new_and_nothing_changed_means_the_run_is_skipped(tmp_path):
    source_folder = build_source_folder(tmp_path, [])
    decision = decide_load_mode(
        StubConnection(
            answers(
                published_run=[(5,)],
                configuration_stored=[(3,)],
                configuration_published=[(1,)],
                latest_month=[(date(2026, 11, 1),)],
            )
        ),
        PROJECT_ROOT,
        source_folder,
    )
    assert decision.load_mode == SKIPPED
    assert not decision.should_run


def test_a_changed_configuration_forces_a_full_load_even_with_no_new_files(tmp_path):
    """A weight change makes every published score wrong, so it cannot wait for a new file."""
    source_folder = build_source_folder(tmp_path, [])
    changed_configuration = parse_scoring_configuration(MINIMAL_CONFIGURATION.format(weight=42))
    decision = decide_load_mode(
        StubConnection(
            answers(
                published_run=[(5,)],
                configuration_stored=[],  # this hash has never been stored
                latest_month=[(date(2026, 11, 1),)],
            )
        ),
        PROJECT_ROOT,
        source_folder,
        configuration=changed_configuration,
    )
    assert decision.load_mode == FULL
    assert "configuration has changed" in decision.reason


def test_a_configuration_that_was_stored_but_never_published_also_forces_a_full_load(tmp_path):
    """A failed run can store a configuration without ever publishing with it."""
    source_folder = build_source_folder(tmp_path, [])
    decision = decide_load_mode(
        StubConnection(
            answers(
                published_run=[(5,)],
                configuration_stored=[(9,)],
                configuration_published=[],  # no published run used it
                latest_month=[(date(2026, 11, 1),)],
            )
        ),
        PROJECT_ROOT,
        source_folder,
    )
    assert decision.load_mode == FULL


@pytest.mark.parametrize("requested", [FULL, INCREMENTAL])
def test_asking_for_a_mode_overrides_the_decision(tmp_path, requested):
    source_folder = build_source_folder(tmp_path, [])
    decision = decide_load_mode(
        StubConnection(answers(published_run=[(5,)], latest_month=[(date(2026, 11, 1),)])),
        PROJECT_ROOT,
        source_folder,
        requested_mode=requested,
    )
    assert decision.load_mode == requested


def test_a_requested_month_is_used_instead_of_the_latest(tmp_path):
    source_folder = build_source_folder(tmp_path, ["indicators_2026_11.csv"])
    decision = decide_load_mode(
        StubConnection(answers(published_run=[], latest_month=[(date(2026, 11, 1),)])),
        PROJECT_ROOT,
        source_folder,
        requested_month=date(2026, 6, 1),
    )
    assert decision.reporting_month == date(2026, 6, 1)


def test_the_month_is_taken_from_the_new_files_when_nothing_is_loaded_yet(tmp_path):
    source_folder = build_source_folder(
        tmp_path, ["indicators_2026_09.csv", "indicators_2026_11.csv"]
    )
    decision = decide_load_mode(
        StubConnection(answers(published_run=[], latest_month=[(None,)])),
        PROJECT_ROOT,
        source_folder,
    )
    assert decision.reporting_month == date(2026, 11, 1)


# --- the quality gate -----------------------------------------------------------------------------

def check(name: str, severity: str, status: str) -> CheckResult:
    return CheckResult(name, "object", severity, status)


def test_only_error_checks_stop_a_run_being_published():
    """A warning means look at it; an error means do not put this in front of staff."""
    results = [
        check("a", "ERROR", "PASSED"),
        check("b", "WARNING", "FAILED"),
        check("c", "WARNING", "PASSED"),
    ]
    assert failed_error_checks(results) == []


def test_a_failed_error_check_is_reported():
    results = [check("scores_in_range_and_bands_valid", "ERROR", "FAILED")]
    failures = failed_error_checks(results)
    assert [result.check_name for result in failures] == ["scores_in_range_and_bands_valid"]


def test_several_failures_are_all_reported():
    results = [
        check("a", "ERROR", "FAILED"),
        check("b", "ERROR", "FAILED"),
        check("c", "WARNING", "FAILED"),
    ]
    assert len(failed_error_checks(results)) == 2
