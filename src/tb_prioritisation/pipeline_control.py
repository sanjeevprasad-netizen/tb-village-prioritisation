"""Deciding what a run should do, and finishing it. The functions the DAG tasks call.

Keeping these out of the DAG file is what lets them be tested without Airflow: the DAG becomes a
list of names and an order, and everything that can be wrong lives here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .configuration import ScoringConfiguration, load_scoring_configuration
from .ingestion.file_discovery import discover_files, select_files_not_yet_loaded
from .ingestion.loading import already_loaded_files
from .pipeline_run import (
    current_published_run,
    latest_reporting_month_available,
    start_run,
    store_configuration_version,
)

FULL = "full"
INCREMENTAL = "incremental"
SKIPPED = "skipped"


@dataclass
class LoadDecision:
    load_mode: str
    reporting_month: date | None
    reason: str
    new_file_count: int = 0

    @property
    def should_run(self) -> bool:
        return self.load_mode != SKIPPED


def decide_load_mode(
    connection,
    project_root: Path,
    source_drop_folder: Path,
    requested_mode: str = "auto",
    requested_month: date | None = None,
    configuration: ScoringConfiguration | None = None,
) -> LoadDecision:
    """Work out whether this run should do a full reload, an incremental one, or nothing.

    A new configuration forces a full reload even when no file has arrived, because a weight
    change means every village's score is now wrong and leaving the old ones published would be
    showing numbers the configuration no longer produces.
    """
    configuration = configuration or load_scoring_configuration(project_root)

    discovered, _ = discover_files(source_drop_folder)
    new_files = select_files_not_yet_loaded(discovered, already_loaded_files(connection))
    new_file_count = len(new_files)

    reporting_month = requested_month or latest_reporting_month_available(connection)
    if reporting_month is None:
        reporting_month = _month_from_new_files(new_files)

    if requested_mode in (FULL, INCREMENTAL):
        return LoadDecision(
            requested_mode, reporting_month, f"{requested_mode} was asked for", new_file_count
        )

    if current_published_run(connection) is None:
        return LoadDecision(FULL, reporting_month, "nothing has been published yet", new_file_count)

    if _configuration_is_new(connection, configuration):
        return LoadDecision(
            FULL, reporting_month, "the scoring configuration has changed", new_file_count
        )

    if new_file_count:
        return LoadDecision(
            INCREMENTAL, reporting_month, f"{new_file_count} new files", new_file_count
        )

    return LoadDecision(SKIPPED, reporting_month, "no new files and no configuration change", 0)


def _month_from_new_files(new_files) -> date | None:
    months = [item.reporting_month for item in new_files if item.reporting_month is not None]
    return max(months) if months else None


def _configuration_is_new(connection, configuration: ScoringConfiguration) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT configuration_version_identifier
            FROM operations.configuration_version WHERE configuration_hash = %s
            """,
            (configuration.configuration_hash,),
        )
        stored = cursor.fetchone()
        if stored is None:
            return True
        cursor.execute(
            """
            SELECT 1 FROM operations.pipeline_run AS run
            JOIN gold.current_published_run AS published
              ON published.pipeline_run_identifier = run.pipeline_run_identifier
            WHERE run.configuration_version_identifier = %s
            """,
            (int(stored[0]),),
        )
        return cursor.fetchone() is None


def begin_run(
    connection,
    decision: LoadDecision,
    project_root: Path,
    airflow_run_identifier: str | None = None,
) -> int:
    configuration = load_scoring_configuration(project_root)
    configuration_version = store_configuration_version(connection, configuration)
    return start_run(
        connection, decision.load_mode, decision.reporting_month, configuration_version,
        airflow_run_identifier,
    )


def record_skipped_run(
    connection, project_root: Path, decision: LoadDecision, airflow_run_identifier: str | None = None
) -> int:
    """Write a run row even when there is nothing to do, so the history has no silent gaps."""
    from .pipeline_run import finish_run

    configuration = load_scoring_configuration(project_root)
    configuration_version = store_configuration_version(connection, configuration)
    pipeline_run_identifier = start_run(
        connection, INCREMENTAL, decision.reporting_month, configuration_version,
        airflow_run_identifier,
    )
    finish_run(connection, pipeline_run_identifier, "SKIPPED", failure_message=decision.reason)
    return pipeline_run_identifier
