"""Tests for finding files and deciding which are new."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from tb_prioritisation.ingestion.file_discovery import (
    compute_checksum,
    discover_files,
    reporting_month_from_file_name,
    select_files_not_yet_loaded,
    source_name_for_file,
)


def build_source_drop_folder(tmp_path: Path) -> Path:
    source_drop_folder = tmp_path / "source_drops"
    for folder_name in ("village_master", "health_facilities", "indicators_monthly", "cases_monthly"):
        (source_drop_folder / folder_name).mkdir(parents=True)
    (source_drop_folder / "village_master" / "village_master.csv").write_text("a,b\n1,2\n")
    (source_drop_folder / "village_master" / "village_boundaries.geojson").write_text("{}")
    (source_drop_folder / "village_master" / "block_boundaries.geojson").write_text("{}")
    (source_drop_folder / "village_master" / "district_boundaries.geojson").write_text("{}")
    (source_drop_folder / "health_facilities" / "health_facilities.csv").write_text("a\n1\n")
    (source_drop_folder / "indicators_monthly" / "indicators_2026_11.csv").write_text("a\n1\n")
    (source_drop_folder / "cases_monthly" / "cases_2026_11.csv").write_text("a\n1\n")
    return source_drop_folder


def test_every_expected_file_is_recognised(tmp_path):
    source_drop_folder = build_source_drop_folder(tmp_path)
    discovered, unrecognised = discover_files(source_drop_folder)
    assert unrecognised == []
    assert {item.source_name for item in discovered} == {
        "village_master", "village_boundaries", "block_boundaries", "district_boundaries",
        "health_facilities", "indicators_monthly", "cases_monthly",
    }


def test_a_file_with_an_unexpected_name_is_reported_not_ignored(tmp_path):
    """Skipping it quietly would mean a month of data never arriving and nobody noticing."""
    source_drop_folder = build_source_drop_folder(tmp_path)
    (source_drop_folder / "indicators_monthly" / "indicators_november.csv").write_text("a\n1\n")

    discovered, unrecognised = discover_files(source_drop_folder)
    assert len(unrecognised) == 1
    assert unrecognised[0][0].name == "indicators_november.csv"
    assert "does not match any expected pattern" in unrecognised[0][1]


def test_the_month_is_read_from_the_file_name():
    assert reporting_month_from_file_name("indicators_monthly", "indicators_2026_11.csv") == date(
        2026, 11, 1
    )
    assert reporting_month_from_file_name("cases_monthly", "cases_2024_01.csv") == date(2024, 1, 1)
    assert reporting_month_from_file_name("village_master", "village_master.csv") is None


def test_the_source_is_decided_by_folder_and_name(tmp_path):
    source_drop_folder = build_source_drop_folder(tmp_path)
    assert (
        source_name_for_file(source_drop_folder / "village_master" / "village_boundaries.geojson")
        == "village_boundaries"
    )
    assert (
        source_name_for_file(source_drop_folder / "cases_monthly" / "cases_2026_11.csv")
        == "cases_monthly"
    )
    assert source_name_for_file(source_drop_folder / "cases_monthly" / "notes.txt") is None


def test_the_checksum_changes_only_when_the_contents_change(tmp_path):
    first_path = tmp_path / "first.csv"
    second_path = tmp_path / "second.csv"
    first_path.write_text("village_code\n373367\n")
    second_path.write_text("village_code\n373367\n")
    assert compute_checksum(first_path) == compute_checksum(second_path)

    second_path.write_text("village_code\n373368\n")
    assert compute_checksum(first_path) != compute_checksum(second_path)


def test_a_file_already_in_the_load_log_is_skipped(tmp_path):
    source_drop_folder = build_source_drop_folder(tmp_path)
    discovered, _ = discover_files(source_drop_folder)
    already_loaded = {
        (item.source_name, item.file_name, item.checksum) for item in discovered
    }
    assert select_files_not_yet_loaded(discovered, already_loaded) == []


def test_a_corrected_file_with_the_same_name_is_treated_as_new(tmp_path):
    """A new checksum is what makes a correction get picked up."""
    source_drop_folder = build_source_drop_folder(tmp_path)
    discovered, _ = discover_files(source_drop_folder)
    already_loaded = {
        (item.source_name, item.file_name, item.checksum) for item in discovered
    }

    corrected_path = source_drop_folder / "indicators_monthly" / "indicators_2026_11.csv"
    corrected_path.write_text("a\n2\n")
    discovered_again, _ = discover_files(source_drop_folder)

    new_files = select_files_not_yet_loaded(discovered_again, already_loaded)
    assert [item.file_name for item in new_files] == ["indicators_2026_11.csv"]
