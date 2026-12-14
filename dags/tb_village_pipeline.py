"""The monthly pipeline. Section 9.

The DAG is deliberately thin. Every task is a few lines that open a connection and call a function
from `src/tb_prioritisation`, so the work can be run, tested and debugged without Airflow, and the
DAG holds only the order and the failure behaviour.

    choose_load_mode -> extract_new_files -> validate_and_quarantine -> load_silver
    -> build_indicators -> score_villages -> detect_clusters_and_hotspots
    -> evaluate_run -> quality_gate -> publish_run -> record_run

The gate sits between evaluating the run and publishing it, so a run that fails a check writes
everything it computed and then simply does not become the published one. The previous run stays
live, which is the behaviour that matters: staff see last month's map rather than no map.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

import pendulum

# Airflow 3 moved these into airflow.sdk and warns about the old paths; Airflow 2 has only the
# old paths. Trying the new ones first means the file runs clean on either version, which matters
# because the image is pinned to 2.x while 3.x is what a new deployment would install.
try:  # Airflow 3
    from airflow.sdk import Param, dag, task
except ImportError:  # Airflow 2
    from airflow.decorators import dag, task
    from airflow.models.param import Param

try:  # Airflow 3
    from airflow.task.trigger_rule import TriggerRule
except ImportError:  # Airflow 2
    from airflow.utils.trigger_rule import TriggerRule

from airflow.exceptions import AirflowFailException, AirflowSkipException

PROJECT_ROOT = Path(os.environ.get("TB_PROJECT_ROOT", "/opt/project"))

DEFAULT_ARGUMENTS = {
    "owner": "tb-prioritisation",
    # Two retries, because the usual reason a task fails is a connection that was not there for a
    # moment, and the usual fix is to try it again.
    "retries": 2,
    "retry_delay": pendulum.duration(minutes=2),
}


def _connection():
    from tb_prioritisation.database import open_connection

    return open_connection()


def _pipeline_configuration() -> dict:
    import yaml

    return yaml.safe_load((PROJECT_ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8"))


def _source_drop_folder() -> Path:
    return PROJECT_ROOT / _pipeline_configuration()["source_drop_folder"]


@dag(
    dag_id="tb_village_pipeline",
    description="Score villages for TB follow-up and publish the map",
    schedule="@monthly",
    start_date=pendulum.datetime(2026, 1, 1, tz="Asia/Kolkata"),
    catchup=False,
    # One run at a time: two runs writing silver and gold together would interleave.
    max_active_runs=1,
    default_args=DEFAULT_ARGUMENTS,
    tags=["tuberculosis", "geospatial"],
    params={
        "load_mode": Param("auto", enum=["auto", "full", "incremental"]),
        "reporting_month": Param(
            None, type=["null", "string"], description="YYYY-MM; blank means the latest loaded"
        ),
    },
)
def tb_village_pipeline():

    @task
    def choose_load_mode(**context) -> dict:
        """Decide what this run does, and open it. Nothing new means nothing to do."""
        from datetime import date

        from tb_prioritisation.pipeline_control import (
            begin_run,
            decide_load_mode,
            record_skipped_run,
        )

        parameters = context["params"]
        requested_month = None
        if parameters.get("reporting_month"):
            year_text, month_text = str(parameters["reporting_month"]).split("-")[:2]
            requested_month = date(int(year_text), int(month_text), 1)

        with _connection() as connection:
            decision = decide_load_mode(
                connection, PROJECT_ROOT, _source_drop_folder(),
                requested_mode=str(parameters.get("load_mode", "incremental")),
                requested_month=requested_month,
            )
            if not decision.should_run:
                record_skipped_run(connection, PROJECT_ROOT, decision, context["run_id"])
                connection.commit()
                raise AirflowSkipException(f"Nothing to do: {decision.reason}")

            pipeline_run_identifier = begin_run(
                connection, decision, PROJECT_ROOT, context["run_id"]
            )
            connection.commit()

        print(f"Run {pipeline_run_identifier}: {decision.load_mode} because {decision.reason}")
        return {
            "pipeline_run_identifier": pipeline_run_identifier,
            "load_mode": decision.load_mode,
            "reporting_month": decision.reporting_month.isoformat(),
            "started_at": time.time(),
        }

    @task
    def extract_new_files(run: dict) -> dict:
        """Write every new file to bronze exactly as it arrived."""
        from tb_prioritisation.ingestion.pipeline_tasks import StageReport, extract_new_files as extract

        report = StageReport()
        with _connection() as connection:
            extracted = extract(connection, _source_drop_folder(), report)
            connection.commit()

        for message in report.messages:
            print(message)
        return {
            **run,
            "extracted_files": [item.as_dictionary() for item in extracted],
            "quarantined_file_count": report.quarantined_file_count,
        }

    @task
    def validate_and_quarantine(run: dict) -> dict:
        """Apply the section 10 rules. Bad data must not reach a score."""
        from datetime import date

        from tb_prioritisation.ingestion.pipeline_tasks import (
            ExtractedFile,
            StageReport,
            validate_and_quarantine as validate,
        )

        extracted = [ExtractedFile.from_dictionary(item) for item in run["extracted_files"]]
        configuration = _pipeline_configuration()
        report = StageReport()
        with _connection() as connection:
            validate(
                connection, extracted, date.today(),
                float(configuration["rejected_row_circuit_breaker_fraction"]), report,
            )
            connection.commit()

        for message in report.messages:
            print(message)
        return {**run, "rejected_row_count": report.rejected_row_count}

    @task
    def load_silver(run: dict) -> dict:
        """Promote what passed. A full run rebuilds silver from bronze first."""
        from tb_prioritisation.ingestion.pipeline_tasks import (
            ExtractedFile,
            StageReport,
            load_silver as promote,
            reload_silver_from_bronze,
            truncate_silver_facts,
        )

        extracted = [ExtractedFile.from_dictionary(item) for item in run["extracted_files"]]
        report = StageReport()
        with _connection() as connection:
            if run["load_mode"] == "full":
                print("Full reload: emptying the silver fact tables and rebuilding from bronze")
                truncate_silver_facts(connection)
                promote(connection, extracted, _source_drop_folder(), report)
                reload_silver_from_bronze(connection, report)
            else:
                promote(connection, extracted, _source_drop_folder(), report)
            connection.commit()

        for message in report.messages:
            print(message)
        print(f"{report.loaded_row_count} rows promoted to silver")
        return {**run, "loaded_row_count": report.loaded_row_count}

    @task
    def build_indicators(run: dict) -> dict:
        """Twelve-month aggregation and smoothing, for every village."""
        from datetime import date

        from tb_prioritisation.configuration import load_scoring_configuration
        from tb_prioritisation.indicators.calculation import build_indicator_values
        from tb_prioritisation.scoring.runner import (
            facility_file_date,
            load_measures,
            load_villages,
            write_indicator_values,
        )

        reporting_month = date.fromisoformat(run["reporting_month"])
        configuration = load_scoring_configuration(PROJECT_ROOT)
        with _connection() as connection:
            villages = load_villages(connection)
            measures = load_measures(connection, reporting_month, configuration.window_months)
            indicator_frame = build_indicator_values(
                measures, villages, reporting_month, configuration,
                facility_file_date=facility_file_date(connection),
            )
            written = write_indicator_values(connection, indicator_frame, reporting_month)
            connection.commit()

        print(f"{written} indicator rows for {len(villages)} villages")
        return {**run, "village_count": len(villages)}

    @task
    def score_villages(run: dict) -> dict:
        """Score, band, rank and explain. Sections 8.3 and 8.4."""
        from datetime import date

        from tb_prioritisation.configuration import load_scoring_configuration
        from tb_prioritisation.scoring.risk_score import score_all_villages
        from tb_prioritisation.scoring.runner import load_villages, write_scores

        reporting_month = date.fromisoformat(run["reporting_month"])
        configuration = load_scoring_configuration(PROJECT_ROOT)
        with _connection() as connection:
            villages = load_villages(connection)
            indicator_frame = _read_indicator_frame(connection, reporting_month)
            scores = score_all_villages(
                indicator_frame, villages, reporting_month, configuration
            )
            write_scores(
                connection, scores, run["pipeline_run_identifier"], reporting_month
            )
            connection.commit()

        print(f"{len(scores)} villages scored")
        return {**run, "villages_scored_count": len(scores)}

    @task
    def detect_clusters_and_hotspots(run: dict) -> dict:
        """Sections 8.5 and 8.6. Hotspots cover the whole area, since each depends on neighbours."""
        from datetime import date

        from tb_prioritisation.spatial.runner import run_clusters_and_hotspots

        reporting_month = date.fromisoformat(run["reporting_month"])
        with _connection() as connection:
            summary = run_clusters_and_hotspots(
                connection, run["pipeline_run_identifier"], reporting_month, PROJECT_ROOT
            )
            connection.commit()

        print(f"{summary['cluster_count']} clusters, hotspots: {summary['hotspot_counts']}")
        return {**run, **summary}

    @task
    def evaluate_run(run: dict) -> dict:
        """Record the checks and the metrics. Nothing is decided here; the gate decides."""
        from datetime import date

        from tb_prioritisation.evaluation.checks import run_data_quality_checks, store_check_results
        from tb_prioritisation.evaluation.metrics import collect_run_metrics, store_metrics

        reporting_month = date.fromisoformat(run["reporting_month"])
        with _connection() as connection:
            results = run_data_quality_checks(
                connection, run["pipeline_run_identifier"], reporting_month
            )
            store_check_results(connection, run["pipeline_run_identifier"], results)
            store_metrics(
                connection, run["pipeline_run_identifier"],
                collect_run_metrics(connection, run["pipeline_run_identifier"]),
            )
            connection.commit()

        for result in results:
            if result.failed:
                print(
                    f"{result.severity} {result.check_name}: observed {result.observed_value}, "
                    f"threshold {result.threshold_value}"
                )
        return {
            **run,
            "failed_error_checks": [r.check_name for r in results if r.failed and r.severity == "ERROR"],
            "failed_warning_checks": [r.check_name for r in results if r.failed and r.severity == "WARNING"],
        }

    @task
    def quality_gate(run: dict) -> dict:
        """Stop a run that is not fit to publish, so the last good one stays live."""
        failures = run.get("failed_error_checks") or []
        if failures:
            raise AirflowFailException(
                "This run is not fit to publish. Checks that failed: "
                + ", ".join(failures)
                + ". The previously published run stays live."
            )
        if run.get("failed_warning_checks"):
            print(f"Warnings, publishing anyway: {', '.join(run['failed_warning_checks'])}")
        return run

    @task
    def publish_run_task(run: dict) -> dict:
        """Point the application at this run, in one statement."""
        from tb_prioritisation.pipeline_run import publish_run

        with _connection() as connection:
            publish_run(connection, run["pipeline_run_identifier"])
            connection.commit()

        print(f"Run {run['pipeline_run_identifier']} is now the published run")
        return run

    @task(trigger_rule=TriggerRule.ALL_DONE)
    def record_run(run: dict) -> None:
        """Close the run off however it ended, so a failure is recorded rather than left RUNNING."""
        from tb_prioritisation.pipeline_run import (
            current_published_run,
            finish_run,
            record_task_duration,
        )

        pipeline_run_identifier = run["pipeline_run_identifier"]
        with _connection() as connection:
            published = current_published_run(connection)
            was_published = published == pipeline_run_identifier
            finish_run(
                connection,
                pipeline_run_identifier,
                "PUBLISHED" if was_published else "FAILED",
                villages_scored_count=run.get("villages_scored_count"),
                failure_message=None
                if was_published
                else "the run did not reach publication; see the quality checks",
            )
            record_task_duration(
                connection, pipeline_run_identifier, "whole_run",
                time.time() - float(run["started_at"]),
            )
            connection.commit()

        print(f"Run {pipeline_run_identifier} finished as {'PUBLISHED' if was_published else 'FAILED'}")

    opened = choose_load_mode()
    extracted = extract_new_files(opened)
    validated = validate_and_quarantine(extracted)
    promoted = load_silver(validated)
    indicators = build_indicators(promoted)
    scored = score_villages(indicators)
    spatial = detect_clusters_and_hotspots(scored)
    evaluated = evaluate_run(spatial)
    gated = quality_gate(evaluated)
    published = publish_run_task(gated)
    record_run(published)


def _read_indicator_frame(connection, reporting_month):
    """Read back the indicator rows this run wrote, as the scoring functions expect them."""
    import pandas

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village.village_code, indicator.indicator_code, indicator.raw_value,
                   indicator.smoothed_value, indicator.latest_as_of_date, indicator.is_missing,
                   indicator.months_with_data
            FROM silver.village_indicator_value AS indicator
            JOIN silver.village AS village
              ON village.village_identifier = indicator.village_identifier
            WHERE indicator.reporting_month = %s
            """,
            (reporting_month,),
        )
        rows = cursor.fetchall()
    return pandas.DataFrame(
        rows,
        columns=[
            "village_code", "indicator_code", "raw_value", "smoothed_value",
            "latest_as_of_date", "is_missing", "months_with_data",
        ],
    )


tb_village_pipeline()
