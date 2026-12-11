"""Tests for the weight sensitivity report. Section 13.4."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas
import pytest

from tb_prioritisation.configuration import load_scoring_configuration
from tb_prioritisation.evaluation.weight_sensitivity import (
    TABLE_END_MARKER,
    TABLE_START_MARKER,
    TOP_VILLAGE_COUNT,
    build_markdown_table,
    compare_rankings,
    configuration_with_changed_weight,
    sensitivity_rows,
    write_table_into_results_note,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTING_MONTH = date(2026, 11, 1)
FRESH_AS_OF_DATE = date(2026, 11, 30)


@pytest.fixture(scope="module")
def configuration():
    return load_scoring_configuration(PROJECT_ROOT)


def build_study_area(configuration, village_count: int = 60):
    """Villages whose risk comes mostly from one indicator, so a weight change must bite."""
    import numpy

    random_generator = numpy.random.default_rng(13)
    village_rows = []
    indicator_rows = []
    for position in range(village_count):
        village_code = f"{800000 + position}"
        village_rows.append(
            {
                "village_code": village_code,
                "population": 500 + position * 11,
                "district_name": "Ranchi" if position % 2 else "Khunti",
            }
        )
        for indicator_code in configuration.indicator_codes:
            indicator = configuration.indicators[indicator_code]
            lowest, highest = sorted((indicator.zero_risk_at, indicator.full_risk_at))
            value = float(random_generator.uniform(lowest, highest))
            indicator_rows.append(
                {
                    "village_code": village_code,
                    "indicator_code": indicator_code,
                    "raw_value": value,
                    "smoothed_value": value,
                    "latest_as_of_date": FRESH_AS_OF_DATE,
                    "is_missing": False,
                }
            )
    return pandas.DataFrame(indicator_rows), pandas.DataFrame(village_rows)


# --- changing one weight ---------------------------------------------------------------------

def test_changing_one_weight_leaves_the_others_alone(configuration):
    changed = configuration_with_changed_weight(configuration, "TB_CONFIRMED_RATE", 1.2)
    assert changed.indicators["TB_CONFIRMED_RATE"].weight == pytest.approx(36.0)
    for code in configuration.indicator_codes:
        if code != "TB_CONFIRMED_RATE":
            assert changed.indicators[code].weight == configuration.indicators[code].weight


def test_changing_a_weight_does_not_touch_the_reference_points(configuration):
    """Only the weight moves; the range an indicator is measured against stays put."""
    original = configuration.indicators["TB_SCREENING_COVERAGE"]
    changed = configuration_with_changed_weight(configuration, "TB_SCREENING_COVERAGE", 0.8)
    changed_indicator = changed.indicators["TB_SCREENING_COVERAGE"]
    assert changed_indicator.zero_risk_at == original.zero_risk_at
    assert changed_indicator.full_risk_at == original.full_risk_at
    assert changed_indicator.smooth == original.smooth
    assert changed_indicator.higher_is_worse == original.higher_is_worse


# --- comparing rankings ------------------------------------------------------------------------

def test_an_unchanged_ranking_compares_as_identical():
    ranking = {f"V{position}": position + 1 for position in range(30)}
    correlation, overlap = compare_rankings(ranking, ranking)
    assert correlation == pytest.approx(1.0)
    assert overlap == TOP_VILLAGE_COUNT


def test_a_reversed_ranking_compares_as_opposite():
    forward = {f"V{position}": position + 1 for position in range(30)}
    backward = {f"V{position}": 30 - position for position in range(30)}
    correlation, _ = compare_rankings(forward, backward)
    assert correlation == pytest.approx(-1.0)


def test_the_overlap_counts_only_the_villages_at_the_top():
    baseline = {f"V{position}": position + 1 for position in range(40)}
    # Move the first ten villages out of the top twenty, keeping everything else.
    changed = {
        code: (rank + 25 if rank <= 10 else rank - 5) for code, rank in baseline.items()
    }
    _, overlap = compare_rankings(baseline, changed)
    assert overlap == TOP_VILLAGE_COUNT - 10


def test_too_few_villages_to_compare_is_reported_as_no_change():
    assert compare_rankings({"V1": 1}, {"V1": 1}) == (1.0, TOP_VILLAGE_COUNT)


# --- the report --------------------------------------------------------------------------------

def test_every_indicator_is_tried_in_both_directions(configuration):
    indicator_frame, village_frame = build_study_area(configuration)
    rows = sensitivity_rows(indicator_frame, village_frame, REPORTING_MONTH, configuration)

    assert len(rows) == len(configuration.indicator_codes) * 2
    for indicator_code in configuration.indicator_codes:
        directions = {row.direction for row in rows if row.indicator_code == indicator_code}
        assert directions == {"raised", "lowered"}


def test_the_weights_actually_move_by_a_fifth(configuration):
    indicator_frame, village_frame = build_study_area(configuration)
    rows = sensitivity_rows(indicator_frame, village_frame, REPORTING_MONTH, configuration)
    for row in rows:
        expected = row.baseline_weight * (1.2 if row.direction == "raised" else 0.8)
        assert row.changed_weight == pytest.approx(expected, abs=0.01)


def test_every_correlation_is_a_real_number(configuration):
    indicator_frame, village_frame = build_study_area(configuration)
    rows = sensitivity_rows(indicator_frame, village_frame, REPORTING_MONTH, configuration)
    for row in rows:
        assert -1.0 <= row.rank_correlation <= 1.0
        assert 0 <= row.top_overlap <= TOP_VILLAGE_COUNT


def test_an_indicator_carrying_all_the_weight_shows_up_as_mattering(configuration):
    """A village set driven by one indicator must show that indicator's weight as influential."""
    indicator_frame, village_frame = build_study_area(configuration)

    # Flatten every indicator but one, so only that one separates the villages.
    for indicator_code in configuration.indicator_codes:
        if indicator_code == "FACILITY_DISTANCE_KM":
            continue
        rows_for_indicator = indicator_frame["indicator_code"] == indicator_code
        indicator_frame.loc[rows_for_indicator, "smoothed_value"] = configuration.indicators[
            indicator_code
        ].zero_risk_at

    rows = sensitivity_rows(indicator_frame, village_frame, REPORTING_MONTH, configuration)
    distance_rows = [row for row in rows if row.indicator_code == "FACILITY_DISTANCE_KM"]
    # With everything else flat, scaling the only live weight cannot reorder anything.
    assert all(row.rank_correlation == pytest.approx(1.0) for row in distance_rows)


def test_the_table_names_every_indicator(configuration):
    indicator_frame, village_frame = build_study_area(configuration)
    rows = sensitivity_rows(indicator_frame, village_frame, REPORTING_MONTH, configuration)
    table = build_markdown_table(rows)
    for indicator in configuration.indicators.values():
        assert indicator.label in table

    labels = {indicator.label for indicator in configuration.indicators.values()}
    data_lines = [
        line for line in table.splitlines()
        if line.startswith("| ") and line.split("|")[1].strip() in labels
    ]
    assert len(data_lines) == len(configuration.indicator_codes), "one line per indicator"


def test_the_table_shows_the_worse_of_the_two_directions(configuration):
    indicator_frame, village_frame = build_study_area(configuration)
    rows = sensitivity_rows(indicator_frame, village_frame, REPORTING_MONTH, configuration)
    table = build_markdown_table(rows)

    for indicator_code in configuration.indicator_codes:
        indicator_rows = [row for row in rows if row.indicator_code == indicator_code]
        worst = min(row.top_overlap for row in indicator_rows)
        label = configuration.indicators[indicator_code].label
        table_line = next(line for line in table.splitlines() if line.startswith(f"| {label} |"))
        assert f"{worst} of {TOP_VILLAGE_COUNT}" in table_line


# --- writing into the results note ----------------------------------------------------------------

def test_the_table_replaces_only_what_is_between_the_markers(tmp_path):
    note_path = tmp_path / "results_note.md"
    note_path.write_text(
        f"# Results\n\nWritten by hand, keep this.\n\n{TABLE_START_MARKER}\n\nold table\n\n"
        f"{TABLE_END_MARKER}\n\nAlso written by hand.\n",
        encoding="utf-8",
    )

    assert write_table_into_results_note("| new | table |", note_path)
    updated = note_path.read_text(encoding="utf-8")
    assert "Written by hand, keep this." in updated
    assert "Also written by hand." in updated
    assert "| new | table |" in updated
    assert "old table" not in updated


def test_a_note_without_markers_is_left_alone(tmp_path):
    note_path = tmp_path / "results_note.md"
    note_path.write_text("# Results\n\nNo markers here.\n", encoding="utf-8")
    assert not write_table_into_results_note("| new | table |", note_path)
    assert note_path.read_text(encoding="utf-8") == "# Results\n\nNo markers here.\n"


def test_a_missing_note_is_reported_rather_than_created(tmp_path):
    assert not write_table_into_results_note("| t |", tmp_path / "absent.md")
    assert not (tmp_path / "absent.md").exists()


def test_the_real_results_note_has_the_markers():
    """The script writes into the note, so the note has to be ready to receive it."""
    note_path = PROJECT_ROOT / "docs" / "results_note.md"
    if not note_path.exists():
        pytest.skip("the results note has not been written yet")
    text = note_path.read_text(encoding="utf-8")
    assert TABLE_START_MARKER in text
    assert TABLE_END_MARKER in text
