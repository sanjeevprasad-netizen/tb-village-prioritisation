"""Running indicators and scoring against the database, and writing the results to gold.

The calculation itself lives in pure functions that take dataframes. This module only moves data
in and out of the database, so the arithmetic that decides where staff are sent stays testable
without one.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import date
from pathlib import Path

import pandas

from ..configuration import ScoringConfiguration, load_scoring_configuration
from ..database import open_connection
from ..indicators.calculation import build_indicator_values, window_months
from ..pipeline_run import (
    finish_run,
    latest_reporting_month_available,
    publish_run,
    record_task_duration,
    start_run,
    store_configuration_version,
)
from .risk_score import VillageScore, score_all_villages


def load_villages(connection) -> pandas.DataFrame:
    """Every study village, with the distance to its nearest health facility in kilometres.

    The distance is measured on the geography type, so it is metres on the ellipsoid rather than
    degrees, and the nearest-neighbour operator lets the spatial index do the work.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village.village_code,
                   village.village_name,
                   block.block_code,
                   block.block_name,
                   district.district_name,
                   village.population,
                   nearest.distance_kilometres
            FROM silver.village AS village
            JOIN silver.block AS block ON block.block_identifier = village.block_identifier
            JOIN silver.district AS district
              ON district.district_identifier = block.district_identifier
            LEFT JOIN LATERAL (
                SELECT ST_Distance(
                           village.centre_point::geography, facility.location_point::geography
                       ) / 1000.0 AS distance_kilometres
                FROM silver.health_facility AS facility
                ORDER BY village.centre_point <-> facility.location_point
                LIMIT 1
            ) AS nearest ON true
            ORDER BY village.village_code
            """
        )
        rows = cursor.fetchall()

    return pandas.DataFrame(
        rows,
        columns=[
            "village_code", "village_name", "block_code", "block_name", "district_name",
            "population", "facility_distance_kilometres",
        ],
    )


def load_measures(connection, reporting_month: date, window_length: int) -> pandas.DataFrame:
    months = window_months(reporting_month, window_length)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village.village_code, measure.measure_code, measure.reporting_month,
                   measure.measure_value, measure.as_of_date
            FROM silver.village_measure_monthly AS measure
            JOIN silver.village AS village
              ON village.village_identifier = measure.village_identifier
            WHERE measure.reporting_month = ANY(%s)
            """,
            (months,),
        )
        rows = cursor.fetchall()
    return pandas.DataFrame(
        rows,
        columns=["village_code", "measure_code", "reporting_month", "measure_value", "as_of_date"],
    )


def facility_file_date(connection) -> date | None:
    """When the facility list was last loaded; the freshness date for facility distance."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT max(loaded_at)::date FROM silver.health_facility")
        row = cursor.fetchone()
        return None if row is None else row[0]


def write_indicator_values(
    connection, indicator_frame: pandas.DataFrame, reporting_month: date
) -> int:
    """Replace this month's indicator rows, so re-running the month leaves one set behind."""
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM silver.village_indicator_value WHERE reporting_month = %s",
            (reporting_month,),
        )
        values = [
            (
                reporting_month,
                str(row["village_code"]),
                str(row["indicator_code"]),
                _optional(row.get("numerator")),
                _optional(row.get("denominator")),
                _optional(row.get("raw_value")),
                _optional(row.get("block_reference_value")),
                _optional(row.get("smoothed_value")),
                int(row.get("months_with_data") or 0),
                row.get("latest_as_of_date"),
                bool(row.get("is_missing")),
            )
            for row in indicator_frame.to_dict("records")
        ]
        cursor.executemany(
            """
            INSERT INTO silver.village_indicator_value
                (reporting_month, village_identifier, indicator_code, numerator, denominator,
                 raw_value, block_reference_value, smoothed_value, months_with_data,
                 latest_as_of_date, is_missing)
            VALUES (
                %s,
                (SELECT village_identifier FROM silver.village WHERE village_code = %s),
                %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            values,
        )
    return len(values)


def write_scores(
    connection, scores: list[VillageScore], pipeline_run_identifier: int, reporting_month: date
) -> int:
    """Write the scores and the factor detail they were built from."""
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM gold.village_risk_score WHERE pipeline_run_identifier = %s",
            (pipeline_run_identifier,),
        )
        cursor.execute(
            "DELETE FROM gold.village_risk_score_factor_detail WHERE pipeline_run_identifier = %s",
            (pipeline_run_identifier,),
        )

        cursor.executemany(
            """
            INSERT INTO gold.village_risk_score
                (pipeline_run_identifier, village_identifier, reporting_month, risk_score,
                 risk_band, overall_rank, rank_within_district, data_coverage_fraction,
                 has_stale_data, stale_indicator_codes, missing_indicator_codes, top_factors,
                 explanation_text, oldest_data_date)
            VALUES (
                %s,
                (SELECT village_identifier FROM silver.village WHERE village_code = %s),
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            """,
            [
                (
                    pipeline_run_identifier,
                    score.village_code,
                    reporting_month,
                    score.risk_score,
                    score.risk_band,
                    score.overall_rank,
                    score.rank_within_district,
                    score.data_coverage_fraction,
                    score.has_stale_data,
                    score.stale_indicator_codes,
                    score.missing_indicator_codes,
                    json.dumps(score.top_factors, default=float),
                    score.explanation_text,
                    score.oldest_data_date,
                )
                for score in scores
            ],
        )

        cursor.executemany(
            """
            INSERT INTO gold.village_risk_score_factor_detail
                (pipeline_run_identifier, village_identifier, indicator_code, raw_value,
                 smoothed_value, risk_fraction, weight, contribution_points, is_missing, is_stale)
            VALUES (
                %s,
                (SELECT village_identifier FROM silver.village WHERE village_code = %s),
                %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    pipeline_run_identifier,
                    score.village_code,
                    factor.indicator_code,
                    factor.raw_value,
                    factor.smoothed_value,
                    factor.risk_fraction,
                    factor.weight,
                    factor.contribution_points,
                    factor.is_missing,
                    factor.is_stale,
                )
                for score in scores
                for factor in score.factors
            ],
        )
    return len(scores)


def _optional(value):
    if value is None:
        return None
    try:
        if pandas.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return float(value)


def run_scoring(
    project_root: Path = Path("."),
    reporting_month: date | None = None,
    publish: bool = True,
) -> dict:
    """Build indicators and scores for one month, write them, and publish the run."""
    configuration = load_scoring_configuration(project_root)
    summary: dict = {}

    with open_connection() as connection:
        if reporting_month is None:
            reporting_month = latest_reporting_month_available(connection)
            if reporting_month is None:
                raise RuntimeError(
                    "No measures are loaded, so there is no month to score. Run the ingestion "
                    "first: python -m tb_prioritisation.ingestion.runner"
                )

        configuration_version = store_configuration_version(connection, configuration)
        pipeline_run_identifier = start_run(
            connection, "full", reporting_month, configuration_version
        )
        connection.commit()

        try:
            started_at = time.monotonic()
            villages = load_villages(connection)
            measures = load_measures(connection, reporting_month, configuration.window_months)
            summary["village_count"] = len(villages)
            summary["measure_row_count"] = len(measures)

            indicator_frame = build_indicator_values(
                measures, villages, reporting_month, configuration,
                facility_file_date=facility_file_date(connection),
            )
            write_indicator_values(connection, indicator_frame, reporting_month)
            summary["indicator_row_count"] = len(indicator_frame)
            record_task_duration(
                connection, pipeline_run_identifier, "build_indicators",
                time.monotonic() - started_at,
            )

            scoring_started_at = time.monotonic()
            scores = score_all_villages(indicator_frame, villages, reporting_month, configuration)
            write_scores(connection, scores, pipeline_run_identifier, reporting_month)
            scoring_seconds = time.monotonic() - scoring_started_at
            record_task_duration(
                connection, pipeline_run_identifier, "score_villages", scoring_seconds
            )
            summary["scoring_seconds"] = round(scoring_seconds, 2)

            band_counts: dict[str, int] = {}
            for score in scores:
                band_counts[score.risk_band] = band_counts.get(score.risk_band, 0) + 1
            summary["band_counts"] = band_counts

            spatial_started_at = time.monotonic()
            from ..spatial.runner import run_clusters_and_hotspots

            summary.update(
                run_clusters_and_hotspots(
                    connection, pipeline_run_identifier, reporting_month, project_root
                )
            )
            record_task_duration(
                connection, pipeline_run_identifier, "detect_clusters_and_hotspots",
                time.monotonic() - spatial_started_at,
            )

            summary["pipeline_run_identifier"] = pipeline_run_identifier
            summary["reporting_month"] = reporting_month

            finish_run(connection, pipeline_run_identifier, "PUBLISHED" if publish else "RUNNING",
                       villages_scored_count=len(scores))
            if publish:
                publish_run(connection, pipeline_run_identifier)
            connection.commit()
        except Exception as error:
            connection.rollback()
            finish_run(connection, pipeline_run_identifier, "FAILED", failure_message=str(error))
            connection.commit()
            raise

    return summary


def main(argument_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tb_prioritisation.scoring.runner",
        description="Build indicators and scores for one reporting month, then publish them.",
    )
    parser.add_argument("--project-root", type=Path, default=Path("."))
    parser.add_argument(
        "--reporting-month", default=None, help="YYYY-MM; default is the latest month loaded"
    )
    arguments = parser.parse_args(argument_list)

    reporting_month = None
    if arguments.reporting_month:
        year_text, month_text = arguments.reporting_month.split("-")
        reporting_month = date(int(year_text), int(month_text), 1)

    summary = run_scoring(arguments.project_root, reporting_month)
    print(f"Run {summary['pipeline_run_identifier']} for {summary['reporting_month']:%Y-%m}")
    print(f"  {summary['village_count']} villages, {summary['measure_row_count']} measure rows")
    print(f"  {summary['indicator_row_count']} indicator rows")
    print(f"  scored in {summary['scoring_seconds']} s")
    for band_name, count in sorted(summary["band_counts"].items()):
        print(f"  {band_name}: {count}")
    print(f"  {summary['cases_in_window']} cases in the window")
    print(f"  {summary['cluster_count']} case clusters: {summary['cluster_sizes']}")
    for classification, count in sorted(summary["hotspot_counts"].items()):
        if classification != "NOT_SIGNIFICANT":
            print(f"  {classification}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
