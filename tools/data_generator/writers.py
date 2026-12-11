"""Writing the monthly files the pipeline ingests, and the answer key the tests read."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas

INDICATOR_COLUMNS = ("village_code", "reporting_month", "measure_value", "measure_code", "as_of_date")
CASE_COLUMNS = ("case_identifier", "notified_date", "latitude", "longitude")


def _month_file_suffix(month_start: date) -> str:
    return f"{month_start.year:04d}_{month_start.month:02d}"


def clear_generated_files(folder: Path, pattern: str) -> None:
    """Remove files from an earlier run, so a shorter run never leaves older months behind."""
    folder.mkdir(parents=True, exist_ok=True)
    for existing_path in folder.glob(pattern):
        existing_path.unlink()


def write_indicator_month(
    frame: pandas.DataFrame, month_start: date, folder: Path, drop_column: str | None = None
) -> Path:
    """Write one month of measures. `drop_column` leaves a column out, to exercise validation."""
    folder.mkdir(parents=True, exist_ok=True)
    output_path = folder / f"indicators_{_month_file_suffix(month_start)}.csv"

    output_frame = pandas.DataFrame(
        {
            "village_code": frame["village_code"],
            "reporting_month": pandas.to_datetime(frame["reporting_month"]).dt.strftime("%Y-%m-01"),
            "measure_code": frame["measure_code"],
            "measure_value": frame["measure_value"].map(
                lambda value: "" if pandas.isna(value) else f"{value:g}"
            ),
            "as_of_date": pandas.to_datetime(frame["as_of_date"]).dt.strftime("%Y-%m-%d"),
        }
    )
    if drop_column is not None:
        output_frame = output_frame.drop(columns=[drop_column])
    output_frame.to_csv(output_path, index=False)
    return output_path


def write_case_month(cases: list, month_start: date, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    output_path = folder / f"cases_{_month_file_suffix(month_start)}.csv"
    output_frame = pandas.DataFrame(
        [
            {
                "case_identifier": case.case_identifier,
                "notified_date": case.notified_date.isoformat(),
                "latitude": f"{case.latitude:.6f}",
                "longitude": f"{case.longitude:.6f}",
            }
            for case in cases
        ],
        columns=list(CASE_COLUMNS),
    )
    output_frame.to_csv(output_path, index=False)
    return output_path


def write_planted_truth(cases: list, folder: Path) -> Path:
    """Write which case belongs to which planted cluster. Tests read this; the pipeline never does."""
    folder.mkdir(parents=True, exist_ok=True)
    output_path = folder / "planted_clusters.csv"
    output_frame = pandas.DataFrame(
        [
            {
                "case_identifier": case.case_identifier,
                "planted_cluster_number": (
                    "" if case.planted_cluster_number is None else case.planted_cluster_number
                ),
            }
            for case in sorted(cases, key=lambda case: case.case_identifier)
        ],
        columns=["case_identifier", "planted_cluster_number"],
    )
    output_frame.to_csv(output_path, index=False)
    return output_path
