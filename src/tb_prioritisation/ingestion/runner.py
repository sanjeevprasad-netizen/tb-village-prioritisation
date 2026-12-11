"""Running one ingestion pass from the command line.

The same three stages the pipeline runs as separate tasks, in order, against one connection. The
pipeline and this command therefore do the same work by the same code; this exists so that
ingestion can be run and watched without starting Airflow.
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

import yaml

from ..database import open_connection
from .pipeline_tasks import StageReport, extract_new_files, load_silver, validate_and_quarantine


def load_pipeline_configuration(project_root: Path) -> dict:
    return yaml.safe_load(
        (project_root / "config" / "pipeline.yaml").read_text(encoding="utf-8")
    )


def describe(report: StageReport) -> list[str]:
    lines = [
        f"{report.loaded_file_count} files loaded, {report.skipped_file_count} already loaded, "
        f"{report.quarantined_file_count} quarantined",
        f"{report.loaded_row_count} rows loaded, {report.rejected_row_count} rejected, "
        f"{report.warning_count} warnings",
    ]
    lines.extend(
        f"  warning {rule_name}: {count}"
        for rule_name, count in sorted(report.warnings_by_rule.items(), key=lambda item: -item[1])
    )
    lines.extend(report.messages)
    return lines


def run_ingestion(project_root: Path = Path("."), today: date | None = None) -> StageReport:
    """Capture every new file, check it, and promote what passed."""
    today = today or date.today()
    configuration = load_pipeline_configuration(project_root)
    source_drop_folder = project_root / configuration["source_drop_folder"]
    circuit_breaker_share = float(configuration["rejected_row_circuit_breaker_fraction"])

    report = StageReport()
    with open_connection() as connection:
        extracted = extract_new_files(connection, source_drop_folder, report)
        connection.commit()

        validate_and_quarantine(connection, extracted, today, circuit_breaker_share, report)
        load_silver(connection, extracted, source_drop_folder, report)
        connection.commit()
    return report


def main(argument_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tb_prioritisation.ingestion.runner",
        description="Load every new file in data/source_drops into the database.",
    )
    parser.add_argument("--project-root", type=Path, default=Path("."))
    arguments = parser.parse_args(argument_list)

    for line in describe(run_ingestion(arguments.project_root)):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
