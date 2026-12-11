"""Metrics recorded for every run. Section 13.3.

These are not checks: nothing fails because of them. They exist so that a month-on-month change
can be seen rather than inferred, and so that the question "did anything move, and why" has an
answer that does not depend on anyone having looked at the map last month.
"""

from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass
class Metric:
    metric_name: str
    metric_value: float | None
    detail: dict | None = None


def collect_run_metrics(connection, pipeline_run_identifier: int) -> list[Metric]:
    metrics: list[Metric] = []

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT avg(risk_score)::float,
                   percentile_cont(0.10) WITHIN GROUP (ORDER BY risk_score)::float,
                   percentile_cont(0.90) WITHIN GROUP (ORDER BY risk_score)::float
            FROM gold.village_risk_score
            WHERE pipeline_run_identifier = %s AND risk_band <> 'INSUFFICIENT_DATA'
            """,
            (pipeline_run_identifier,),
        )
        row = cursor.fetchone()
        metrics.append(Metric("score_mean", _as_float(row[0])))
        metrics.append(Metric("score_tenth_percentile", _as_float(row[1])))
        metrics.append(Metric("score_ninetieth_percentile", _as_float(row[2])))

        cursor.execute(
            """
            SELECT risk_band, count(*) FROM gold.village_risk_score
            WHERE pipeline_run_identifier = %s GROUP BY risk_band
            """,
            (pipeline_run_identifier,),
        )
        for band, count in cursor.fetchall():
            metrics.append(Metric(f"villages_in_band_{band}", float(count)))

        cursor.execute(
            """
            SELECT count(*) FILTER (WHERE has_stale_data),
                   count(*) FILTER (WHERE risk_band = 'INSUFFICIENT_DATA')
            FROM gold.village_risk_score WHERE pipeline_run_identifier = %s
            """,
            (pipeline_run_identifier,),
        )
        stale_count, insufficient_count = cursor.fetchone()
        metrics.append(Metric("stale_village_count", float(stale_count)))
        metrics.append(Metric("insufficient_data_village_count", float(insufficient_count)))

        cursor.execute(
            """
            SELECT count(*) FROM gold.village_hotspot
            WHERE pipeline_run_identifier = %s AND hotspot_classification LIKE 'HOT%%'
            """,
            (pipeline_run_identifier,),
        )
        metrics.append(Metric("hotspot_village_count", float(cursor.fetchone()[0])))

        cursor.execute(
            "SELECT count(*), COALESCE(sum(case_count), 0) FROM gold.case_cluster_summary "
            "WHERE pipeline_run_identifier = %s",
            (pipeline_run_identifier,),
        )
        cluster_count, clustered_cases = cursor.fetchone()
        metrics.append(Metric("case_cluster_count", float(cluster_count)))
        metrics.append(Metric("cases_in_clusters", float(clustered_cases)))

        metrics.extend(_comparison_with_previous_run(cursor, pipeline_run_identifier))

        cursor.execute(
            """
            SELECT count(*) FILTER (WHERE resolution_status = 'OPEN') FROM quarantine.rejected_record
            """
        )
        metrics.append(Metric("open_rejected_records", float(cursor.fetchone()[0])))
        cursor.execute(
            "SELECT count(*) FILTER (WHERE resolution_status = 'OPEN') FROM quarantine.rejected_file"
        )
        metrics.append(Metric("open_rejected_files", float(cursor.fetchone()[0])))

    return metrics


def _comparison_with_previous_run(cursor, pipeline_run_identifier: int) -> list[Metric]:
    """How far this run's ranking moved from the last published one."""
    cursor.execute(
        """
        SELECT pipeline_run_identifier FROM operations.pipeline_run
        WHERE run_status = 'PUBLISHED' AND pipeline_run_identifier < %s
        ORDER BY pipeline_run_identifier DESC LIMIT 1
        """,
        (pipeline_run_identifier,),
    )
    row = cursor.fetchone()
    if row is None:
        return [Metric("rank_correlation_with_previous_run", None, {"reason": "no earlier run"})]
    previous_run = int(row[0])

    cursor.execute(
        """
        SELECT corr(a.overall_rank::float, b.overall_rank::float),
               count(*) FILTER (WHERE a.risk_band <> b.risk_band)
        FROM gold.village_risk_score AS a
        JOIN gold.village_risk_score AS b
          ON b.village_identifier = a.village_identifier
         AND b.pipeline_run_identifier = %s
        WHERE a.pipeline_run_identifier = %s
        """,
        (previous_run, pipeline_run_identifier),
    )
    correlation, band_changes = cursor.fetchone()

    cursor.execute(
        """
        WITH current_top AS (
            SELECT village_identifier FROM gold.village_risk_score
            WHERE pipeline_run_identifier = %s AND overall_rank IS NOT NULL
            ORDER BY overall_rank LIMIT 20),
        previous_top AS (
            SELECT village_identifier FROM gold.village_risk_score
            WHERE pipeline_run_identifier = %s AND overall_rank IS NOT NULL
            ORDER BY overall_rank LIMIT 20)
        SELECT count(*) FROM current_top
        WHERE village_identifier IN (SELECT village_identifier FROM previous_top)
        """,
        (pipeline_run_identifier, previous_run),
    )
    top_overlap = int(cursor.fetchone()[0])

    return [
        Metric("rank_correlation_with_previous_run", _as_float(correlation),
               {"compared_with_run": previous_run}),
        Metric("top_twenty_overlap_with_previous_run", float(top_overlap),
               {"compared_with_run": previous_run}),
        Metric("band_changes_from_previous_run", float(band_changes),
               {"compared_with_run": previous_run}),
    ]


def _as_float(value):
    return None if value is None else float(value)


def store_metrics(connection, pipeline_run_identifier: int, metrics: list[Metric]) -> None:
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO operations.evaluation_metric
                (pipeline_run_identifier, metric_name, metric_value, detail)
            VALUES (%s, %s, %s, %s::jsonb)
            """,
            [
                (pipeline_run_identifier, metric.metric_name, metric.metric_value,
                 json.dumps(metric.detail or {}))
                for metric in metrics
            ],
        )
