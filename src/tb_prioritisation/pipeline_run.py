"""Starting, finishing and publishing a pipeline run.

Every gold table is keyed by run, so history is kept and the map can be moved from one run to
another with a single update. Nothing a run writes is visible to the application until
`publish_run` points `gold.current_published_run` at it, which is what stops the map ever showing
a half-written run.
"""

from __future__ import annotations

import subprocess
from datetime import date

from .configuration import ScoringConfiguration


def code_version() -> str:
    """The current commit, when there is one, so a run can be traced back to the code."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return result.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def store_configuration_version(connection, configuration: ScoringConfiguration) -> int:
    """Record the configuration this run used, so a weight change is visible in the history."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO operations.configuration_version
                (configuration_hash, configuration_yaml_text)
            VALUES (%s, %s)
            ON CONFLICT (configuration_hash) DO UPDATE SET configuration_hash = EXCLUDED.configuration_hash
            RETURNING configuration_version_identifier
            """,
            (configuration.configuration_hash, configuration.raw_text),
        )
        return int(cursor.fetchone()[0])


def start_run(
    connection,
    load_mode: str,
    reporting_month: date,
    configuration_version_identifier: int,
    airflow_run_identifier: str | None = None,
) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO operations.pipeline_run
                (airflow_run_identifier, load_mode, reporting_month,
                 configuration_version_identifier, code_version, run_status)
            VALUES (%s, %s, %s, %s, %s, 'RUNNING')
            RETURNING pipeline_run_identifier
            """,
            (
                airflow_run_identifier,
                load_mode,
                reporting_month,
                configuration_version_identifier,
                code_version(),
            ),
        )
        return int(cursor.fetchone()[0])


def finish_run(
    connection,
    pipeline_run_identifier: int,
    run_status: str,
    villages_scored_count: int | None = None,
    failure_message: str | None = None,
) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE operations.pipeline_run
            SET run_status = %s,
                finished_at = now(),
                villages_scored_count = COALESCE(%s, villages_scored_count),
                failure_message = %s
            WHERE pipeline_run_identifier = %s
            """,
            (run_status, villages_scored_count, failure_message, pipeline_run_identifier),
        )


def publish_run(connection, pipeline_run_identifier: int) -> None:
    """Point the application at this run, in one statement so there is no moment in between."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO gold.current_published_run (single_row_lock, pipeline_run_identifier, published_at)
            VALUES (1, %s, now())
            ON CONFLICT (single_row_lock) DO UPDATE
            SET pipeline_run_identifier = EXCLUDED.pipeline_run_identifier,
                published_at = EXCLUDED.published_at
            """,
            (pipeline_run_identifier,),
        )


def current_published_run(connection) -> int | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pipeline_run_identifier FROM gold.current_published_run WHERE single_row_lock = 1")
        row = cursor.fetchone()
        return None if row is None else int(row[0])


def latest_reporting_month_available(connection) -> date | None:
    """The most recent month that has any measures loaded."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT max(reporting_month) FROM silver.village_measure_monthly")
        row = cursor.fetchone()
        return None if row is None or row[0] is None else row[0]


def record_task_duration(
    connection, pipeline_run_identifier: int, task_name: str, duration_seconds: float
) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO operations.task_duration (pipeline_run_identifier, task_name, duration_seconds)
            VALUES (%s, %s, %s)
            """,
            (pipeline_run_identifier, task_name, duration_seconds),
        )
