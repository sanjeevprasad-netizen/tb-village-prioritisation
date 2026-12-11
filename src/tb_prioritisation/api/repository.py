"""Reading the published run out of the database.

Every method here answers from `gold.current_published_run`, so the application never sees a run
that is still being written. The repository is an interface with one real implementation; the
tests supply another that holds rows in memory, which is what lets the endpoints, the filters and
the CSV export be tested without a database.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

# How far a village boundary may be moved when simplifying it for the map. Ten metres is far
# below anything visible at the zoom levels this map allows, and it cuts the file enough to
# matter on a phone connection.
MAP_SIMPLIFY_TOLERANCE_DEGREES = 0.0001


@dataclass
class PublishedRun:
    pipeline_run_identifier: int
    reporting_month: date
    published_at: datetime


class Repository(Protocol):
    def published_run(self) -> PublishedRun | None: ...
    def follow_up_rows(self) -> list[dict]: ...
    def village_detail(self, village_identifier: int) -> dict | None: ...
    def districts_with_blocks(self) -> list[dict]: ...
    def map_extent(self) -> list[float]: ...
    def village_geojson(self) -> dict: ...
    def boundary_geojson(self) -> dict: ...
    def cluster_points(self) -> list[dict]: ...
    def recent_runs(self, limit: int = 20) -> list[dict]: ...
    def open_quarantine_counts(self) -> dict[str, int]: ...


class NoPublishedRunError(RuntimeError):
    """Nothing has been published yet, so there is nothing for the application to show."""


class DatabaseRepository:
    def __init__(self, connection) -> None:
        self._connection = connection

    def _rows(self, statement: str, parameters: tuple = ()) -> list[tuple]:
        with self._connection.cursor() as cursor:
            cursor.execute(statement, parameters)
            return cursor.fetchall()

    def published_run(self) -> PublishedRun | None:
        rows = self._rows(
            """
            SELECT published.pipeline_run_identifier, run.reporting_month, published.published_at
            FROM gold.current_published_run AS published
            JOIN operations.pipeline_run AS run
              ON run.pipeline_run_identifier = published.pipeline_run_identifier
            WHERE published.single_row_lock = 1
            """
        )
        if not rows:
            return None
        return PublishedRun(int(rows[0][0]), rows[0][1], rows[0][2])

    def follow_up_rows(self) -> list[dict]:
        rows = self._rows(
            """
            SELECT village_identifier, village_code, village_name, block_name, district_name,
                   population, risk_score, risk_band, overall_rank, rank_within_district,
                   data_coverage_fraction, has_stale_data, stale_indicator_codes,
                   missing_indicator_codes, top_factors, explanation_text, oldest_data_date,
                   hotspot_classification, is_in_case_cluster
            FROM gold.village_followup_list
            """
        )
        return [
            {
                "village_identifier": int(row[0]),
                "village_code": str(row[1]),
                "village_name": row[2],
                "block_name": row[3],
                "district_name": row[4],
                "population": int(row[5]),
                "risk_score": float(row[6]),
                "risk_band": row[7],
                "overall_rank": None if row[8] is None else int(row[8]),
                "rank_within_district": None if row[9] is None else int(row[9]),
                "data_coverage_fraction": float(row[10]),
                "has_stale_data": bool(row[11]),
                "stale_indicator_codes": list(row[12] or []),
                "missing_indicator_codes": list(row[13] or []),
                "top_factors": row[14] if isinstance(row[14], list) else json.loads(row[14] or "[]"),
                "explanation_text": row[15],
                "oldest_data_date": None if row[16] is None else row[16].isoformat(),
                "hotspot_classification": row[17],
                "is_in_case_cluster": bool(row[18]),
            }
            for row in rows
        ]

    def village_detail(self, village_identifier: int) -> dict | None:
        matching = [
            row
            for row in self.follow_up_rows()
            if row["village_identifier"] == village_identifier
        ]
        if not matching:
            return None
        detail = dict(matching[0])
        detail["indicators"] = self._indicator_detail(village_identifier)
        detail["clusters"] = self._cluster_membership(village_identifier)
        return detail

    def _indicator_detail(self, village_identifier: int) -> list[dict]:
        rows = self._rows(
            """
            SELECT factor.indicator_code, factor.raw_value, factor.smoothed_value,
                   factor.risk_fraction, factor.weight, factor.contribution_points,
                   factor.is_missing, factor.is_stale
            FROM gold.village_risk_score_factor_detail AS factor
            JOIN gold.current_published_run AS published
              ON published.pipeline_run_identifier = factor.pipeline_run_identifier
            WHERE factor.village_identifier = %s
            ORDER BY factor.contribution_points DESC NULLS LAST, factor.indicator_code
            """,
            (village_identifier,),
        )
        return [
            {
                "indicator_code": row[0],
                "raw_value": None if row[1] is None else float(row[1]),
                "smoothed_value": None if row[2] is None else float(row[2]),
                "risk_fraction": None if row[3] is None else float(row[3]),
                "weight": float(row[4]),
                "contribution_points": None if row[5] is None else float(row[5]),
                "is_missing": bool(row[6]),
                "is_stale": bool(row[7]),
            }
            for row in rows
        ]

    def _cluster_membership(self, village_identifier: int) -> list[dict]:
        rows = self._rows(
            """
            SELECT member.cluster_number, member.case_count_in_village, summary.case_count
            FROM gold.case_cluster_village AS member
            JOIN gold.current_published_run AS published
              ON published.pipeline_run_identifier = member.pipeline_run_identifier
            JOIN gold.case_cluster_summary AS summary
              ON summary.pipeline_run_identifier = member.pipeline_run_identifier
             AND summary.cluster_number = member.cluster_number
            WHERE member.village_identifier = %s
            ORDER BY member.cluster_number
            """,
            (village_identifier,),
        )
        return [
            {
                "cluster_number": int(row[0]),
                "case_count_in_village": int(row[1]),
                "case_count_in_cluster": int(row[2]),
            }
            for row in rows
        ]

    def districts_with_blocks(self) -> list[dict]:
        rows = self._rows(
            """
            SELECT district.district_name, block.block_name
            FROM silver.district AS district
            JOIN silver.block AS block
              ON block.district_identifier = district.district_identifier
            WHERE EXISTS (
                SELECT 1 FROM silver.village AS village
                WHERE village.block_identifier = block.block_identifier
            )
            ORDER BY district.district_name, block.block_name
            """
        )
        grouped: dict[str, list[str]] = {}
        for district_name, block_name in rows:
            grouped.setdefault(str(district_name), []).append(str(block_name))
        return [
            {"district_name": name, "blocks": blocks} for name, blocks in sorted(grouped.items())
        ]

    def map_extent(self) -> list[float]:
        rows = self._rows(
            """
            SELECT ST_XMin(extent), ST_YMin(extent), ST_XMax(extent), ST_YMax(extent)
            FROM (SELECT ST_Extent(boundary_polygon) AS extent FROM silver.village) AS bounds
            """
        )
        if not rows or rows[0][0] is None:
            return []
        return [float(value) for value in rows[0]]

    def village_geojson(self) -> dict:
        rows = self._rows(
            """
            SELECT village.village_identifier, village.village_code, village.village_name,
                   score.risk_band, score.risk_score, score.has_stale_data,
                   COALESCE(hotspot.hotspot_classification, 'NOT_SIGNIFICANT'),
                   ST_AsGeoJSON(
                       ST_SimplifyPreserveTopology(village.boundary_polygon, %s)
                   )
            FROM gold.current_published_run AS published
            JOIN gold.village_risk_score AS score
              ON score.pipeline_run_identifier = published.pipeline_run_identifier
            JOIN silver.village AS village
              ON village.village_identifier = score.village_identifier
            LEFT JOIN gold.village_hotspot AS hotspot
              ON hotspot.pipeline_run_identifier = published.pipeline_run_identifier
             AND hotspot.village_identifier = village.village_identifier
            ORDER BY village.village_code
            """,
            (MAP_SIMPLIFY_TOLERANCE_DEGREES,),
        )
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": json.loads(row[7]),
                    "properties": {
                        "village_identifier": int(row[0]),
                        "village_code": str(row[1]),
                        "village_name": row[2],
                        "risk_band": row[3],
                        "risk_score": float(row[4]),
                        "has_stale_data": bool(row[5]),
                        "hotspot_classification": row[6],
                    },
                }
                for row in rows
            ],
        }

    def boundary_geojson(self) -> dict:
        district_rows = self._rows(
            "SELECT district_name, ST_AsGeoJSON(boundary_polygon) FROM silver.district "
            "ORDER BY district_name"
        )
        block_rows = self._rows(
            """
            SELECT block.block_name, district.district_name, ST_AsGeoJSON(block.boundary_polygon)
            FROM silver.block AS block
            JOIN silver.district AS district
              ON district.district_identifier = block.district_identifier
            ORDER BY district.district_name, block.block_name
            """
        )
        features = [
            {
                "type": "Feature",
                "geometry": json.loads(row[1]),
                "properties": {"boundary_kind": "district", "name": row[0]},
            }
            for row in district_rows
        ] + [
            {
                "type": "Feature",
                "geometry": json.loads(row[2]),
                "properties": {
                    "boundary_kind": "block",
                    "name": row[0],
                    "district_name": row[1],
                },
            }
            for row in block_rows
        ]
        return {"type": "FeatureCollection", "features": features}

    def cluster_points(self) -> list[dict]:
        rows = self._rows(
            """
            SELECT summary.cluster_number, summary.case_count, summary.village_count,
                   ST_X(summary.centre_point), ST_Y(summary.centre_point),
                   summary.earliest_notified_date, summary.latest_notified_date
            FROM gold.case_cluster_summary AS summary
            JOIN gold.current_published_run AS published
              ON published.pipeline_run_identifier = summary.pipeline_run_identifier
            ORDER BY summary.cluster_number
            """
        )
        return [
            {
                "cluster_number": int(row[0]),
                "case_count": int(row[1]),
                "village_count": int(row[2]),
                "longitude": float(row[3]),
                "latitude": float(row[4]),
                "earliest_notified_date": row[5].isoformat() if row[5] else None,
                "latest_notified_date": row[6].isoformat() if row[6] else None,
            }
            for row in rows
        ]

    def recent_runs(self, limit: int = 20) -> list[dict]:
        rows = self._rows(
            """
            SELECT run.pipeline_run_identifier, run.load_mode, run.reporting_month,
                   run.run_status, run.started_at, run.finished_at, run.villages_scored_count,
                   run.failure_message,
                   (SELECT count(*) FROM operations.data_quality_check_result AS check_result
                    WHERE check_result.pipeline_run_identifier = run.pipeline_run_identifier
                      AND check_result.check_status = 'FAILED') AS failed_check_count,
                   (SELECT COALESCE(sum(duration_seconds), 0) FROM operations.task_duration AS task
                    WHERE task.pipeline_run_identifier = run.pipeline_run_identifier) AS total_seconds
            FROM operations.pipeline_run AS run
            ORDER BY run.pipeline_run_identifier DESC
            LIMIT %s
            """,
            (limit,),
        )
        return [
            {
                "pipeline_run_identifier": int(row[0]),
                "load_mode": row[1],
                "reporting_month": row[2].isoformat() if row[2] else None,
                "run_status": row[3],
                "started_at": row[4].isoformat() if row[4] else None,
                "finished_at": row[5].isoformat() if row[5] else None,
                "villages_scored_count": row[6],
                "failure_message": row[7],
                "failed_check_count": int(row[8]),
                "total_duration_seconds": float(row[9]),
            }
            for row in rows
        ]

    def open_quarantine_counts(self) -> dict[str, int]:
        file_rows = self._rows(
            "SELECT count(*) FROM quarantine.rejected_file WHERE resolution_status = 'OPEN'"
        )
        record_rows = self._rows(
            "SELECT count(*) FROM quarantine.rejected_record WHERE resolution_status = 'OPEN'"
        )
        return {
            "open_rejected_files": int(file_rows[0][0]),
            "open_rejected_records": int(record_rows[0][0]),
        }
