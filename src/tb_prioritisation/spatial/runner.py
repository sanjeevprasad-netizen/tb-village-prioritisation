"""Running clustering and hotspot detection against the database, and writing the results.

Hotspots are always recomputed for the whole study area rather than for part of it, because each
village's result depends on its neighbours: recomputing one village in isolation would compare it
against a neighbourhood that may itself have changed.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas

from ..configuration import load_scoring_configuration
from .clustering import cases_in_window, detect_case_clusters
from .configuration import load_spatial_configuration


def load_cases(connection) -> pandas.DataFrame:
    """Every case in the database, with the village it was assigned to."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT tuberculosis_case.case_identifier::text,
                   village.village_code,
                   tuberculosis_case.notified_date,
                   ST_X(tuberculosis_case.location_point) AS longitude,
                   ST_Y(tuberculosis_case.location_point) AS latitude
            FROM silver.tuberculosis_case AS tuberculosis_case
            JOIN silver.village AS village
              ON village.village_identifier = tuberculosis_case.village_identifier
            ORDER BY tuberculosis_case.case_identifier
            """
        )
        rows = cursor.fetchall()
    return pandas.DataFrame(
        rows, columns=["case_identifier", "village_code", "notified_date", "longitude", "latitude"]
    )


def load_villages_for_hotspots(connection) -> pandas.DataFrame:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village_code, population,
                   ST_X(centre_point) AS longitude, ST_Y(centre_point) AS latitude
            FROM silver.village
            ORDER BY village_code
            """
        )
        rows = cursor.fetchall()
    return pandas.DataFrame(rows, columns=["village_code", "population", "longitude", "latitude"])


def write_clusters(connection, clusters: list, pipeline_run_identifier: int) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM gold.case_cluster_village WHERE pipeline_run_identifier = %s",
            (pipeline_run_identifier,),
        )
        cursor.execute(
            "DELETE FROM gold.case_cluster_summary WHERE pipeline_run_identifier = %s",
            (pipeline_run_identifier,),
        )
        for cluster in clusters:
            cursor.execute(
                """
                INSERT INTO gold.case_cluster_summary
                    (pipeline_run_identifier, cluster_number, case_count, village_count,
                     member_village_identifiers, centre_point, earliest_notified_date,
                     latest_notified_date)
                VALUES (
                    %s, %s, %s, %s,
                    (SELECT array_agg(village_identifier ORDER BY village_identifier)
                     FROM silver.village WHERE village_code = ANY(%s)),
                    ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s, %s)
                """,
                (
                    pipeline_run_identifier,
                    cluster.cluster_number,
                    cluster.case_count,
                    cluster.village_count,
                    cluster.member_village_codes,
                    cluster.centre_longitude,
                    cluster.centre_latitude,
                    cluster.earliest_notified_date,
                    cluster.latest_notified_date,
                ),
            )
            cursor.executemany(
                """
                INSERT INTO gold.case_cluster_village
                    (pipeline_run_identifier, cluster_number, village_identifier,
                     case_count_in_village)
                VALUES (
                    %s, %s,
                    (SELECT village_identifier FROM silver.village WHERE village_code = %s),
                    %s)
                """,
                [
                    (pipeline_run_identifier, cluster.cluster_number, village_code, count)
                    for village_code, count in sorted(cluster.case_count_by_village.items())
                ],
            )
    return len(clusters)


def write_hotspots(connection, hotspots: list, pipeline_run_identifier: int) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM gold.village_hotspot WHERE pipeline_run_identifier = %s",
            (pipeline_run_identifier,),
        )
        cursor.executemany(
            """
            INSERT INTO gold.village_hotspot
                (pipeline_run_identifier, village_identifier, case_count_in_window,
                 smoothed_case_rate_per_thousand, getis_ord_gi_star_z_score,
                 permutation_p_value, fdr_adjusted_p_value, hotspot_classification)
            VALUES (
                %s,
                (SELECT village_identifier FROM silver.village WHERE village_code = %s),
                %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    pipeline_run_identifier,
                    hotspot.village_code,
                    hotspot.case_count_in_window,
                    hotspot.smoothed_case_rate_per_thousand,
                    hotspot.getis_ord_gi_star_z_score,
                    hotspot.permutation_p_value,
                    hotspot.fdr_adjusted_p_value,
                    hotspot.hotspot_classification,
                )
                for hotspot in hotspots
            ],
        )
    return len(hotspots)


def run_clusters_and_hotspots(
    connection,
    pipeline_run_identifier: int,
    reporting_month: date,
    project_root: Path = Path("."),
) -> dict:
    """Detect clusters and hotspots for one month and write both to gold."""
    from .hotspots import detect_hotspots

    spatial_configuration = load_spatial_configuration(project_root)
    scoring_configuration = load_scoring_configuration(project_root)

    all_cases = load_cases(connection)
    window_cases = cases_in_window(
        all_cases, reporting_month, spatial_configuration.case_window_months
    )

    clustering_result = detect_case_clusters(
        window_cases,
        spatial_configuration.clustering,
        spatial_configuration.projected_coordinate_system,
    )
    write_clusters(connection, clustering_result.clusters, pipeline_run_identifier)

    village_frame = load_villages_for_hotspots(connection)
    case_counts = window_cases["village_code"].astype(str).value_counts().to_dict()
    hotspots = detect_hotspots(
        village_frame,
        case_counts,
        spatial_configuration.hotspots,
        spatial_configuration.projected_coordinate_system,
        scoring_configuration.rate_prior_strength_thousand_people,
    )
    write_hotspots(connection, hotspots, pipeline_run_identifier)

    classification_counts: dict[str, int] = {}
    for hotspot in hotspots:
        classification_counts[hotspot.hotspot_classification] = (
            classification_counts.get(hotspot.hotspot_classification, 0) + 1
        )

    return {
        "cases_in_window": len(window_cases),
        "cluster_count": clustering_result.cluster_count,
        "cluster_sizes": [cluster.case_count for cluster in clustering_result.clusters],
        "hotspot_counts": classification_counts,
    }
