"""Tests for sections 8.5 and 8.6, measured against a known answer key."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy
import pandas
import pytest
from sklearn.metrics import adjusted_rand_score

from tb_prioritisation.spatial.clustering import cases_in_window, detect_case_clusters
from tb_prioritisation.spatial.configuration import load_spatial_configuration
from tb_prioritisation.spatial.hotspots import (
    benjamini_hochberg_adjusted_p_values,
    classify_hotspot,
    detect_hotspots,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def spatial_configuration():
    return load_spatial_configuration(PROJECT_ROOT)


@pytest.fixture(scope="module")
def clustering_result(study_area, spatial_configuration):
    _, case_frame = study_area
    return detect_case_clusters(
        case_frame,
        spatial_configuration.clustering,
        spatial_configuration.projected_coordinate_system,
    )


def planted_labels(case_frame: pandas.DataFrame) -> numpy.ndarray:
    return case_frame["planted_cluster_number"].fillna("BACKGROUND").to_numpy()


# --- clustering ----------------------------------------------------------------------------------

def test_every_planted_cluster_is_found(study_area, clustering_result):
    """At least 70% of each planted cluster's cases must end up in one detected cluster."""
    _, case_frame = study_area
    labels = clustering_result.labels
    planted = planted_labels(case_frame)

    for cluster_number in sorted(set(planted) - {"BACKGROUND"}):
        detected_for_this_cluster = labels[planted == cluster_number]
        found = detected_for_this_cluster[detected_for_this_cluster != -1]
        assert len(found) > 0, f"planted cluster {cluster_number} was not detected at all"
        largest_share = pandas.Series(found).value_counts().iloc[0] / len(detected_for_this_cluster)
        assert largest_share >= 0.70, (
            f"planted cluster {cluster_number} was split: largest share {largest_share:.0%}"
        )


def test_the_clustering_agrees_with_the_answer_key(study_area, clustering_result):
    """Adjusted Rand Index against the planted truth, with background as its own class."""
    _, case_frame = study_area
    index = adjusted_rand_score(planted_labels(case_frame), clustering_result.labels)
    assert index >= 0.70, f"Adjusted Rand Index was {index:.3f}"


def test_the_detected_clusters_are_tight_not_regional(study_area, clustering_result):
    """A cluster should be a group of cases, not a region.

    This is what separates a useful answer from a plausible-looking one: a method that returns
    fifteen-kilometre groups can still score well on recall while telling staff nothing.
    """
    import geopandas

    _, case_frame = study_area
    projected = geopandas.GeoSeries(
        geopandas.points_from_xy(case_frame["longitude"], case_frame["latitude"]), crs="EPSG:4326"
    ).to_crs("EPSG:32645")
    coordinates = numpy.column_stack([projected.x, projected.y])

    for cluster in clustering_result.clusters:
        member_positions = clustering_result.labels == (cluster.cluster_number - 1)
        if not member_positions.any():
            continue
        points = coordinates[member_positions]
        extent_kilometres = numpy.sqrt(((points - points.mean(axis=0)) ** 2).sum(axis=1)).max() / 1000
        assert extent_kilometres < 5.0, (
            f"cluster {cluster.cluster_number} spans {extent_kilometres:.1f} km"
        )


def test_background_only_data_yields_at_most_one_cluster(
    study_area_without_clusters, spatial_configuration
):
    _, case_frame = study_area_without_clusters
    result = detect_case_clusters(
        case_frame,
        spatial_configuration.clustering,
        spatial_configuration.projected_coordinate_system,
    )
    assert result.cluster_count <= 1, f"{result.cluster_count} clusters found in plain background"


def test_the_same_data_gives_the_same_clusters(study_area, spatial_configuration):
    _, case_frame = study_area
    first = detect_case_clusters(
        case_frame, spatial_configuration.clustering,
        spatial_configuration.projected_coordinate_system,
    )
    second = detect_case_clusters(
        case_frame, spatial_configuration.clustering,
        spatial_configuration.projected_coordinate_system,
    )
    assert list(first.labels) == list(second.labels)
    assert [c.case_count for c in first.clusters] == [c.case_count for c in second.clusters]


def test_each_cluster_summary_describes_its_members(clustering_result):
    for cluster in clustering_result.clusters:
        assert cluster.case_count == sum(cluster.case_count_by_village.values())
        assert cluster.village_count == len(cluster.member_village_codes)
        assert cluster.earliest_notified_date <= cluster.latest_notified_date
        assert 84.0 < cluster.centre_longitude < 87.0
        assert 22.0 < cluster.centre_latitude < 24.0


def test_too_few_cases_produce_no_clusters(spatial_configuration):
    tiny_frame = pandas.DataFrame(
        [
            {"case_identifier": "a", "village_code": "V1", "notified_date": date(2026, 1, 1),
             "longitude": 85.0, "latitude": 23.0},
        ]
    )
    result = detect_case_clusters(
        tiny_frame, spatial_configuration.clustering,
        spatial_configuration.projected_coordinate_system,
    )
    assert result.cluster_count == 0


def test_the_window_keeps_only_cases_in_the_last_twelve_months():
    frame = pandas.DataFrame(
        [
            {"case_identifier": "old", "notified_date": date(2025, 1, 15)},
            {"case_identifier": "inside", "notified_date": date(2026, 3, 10)},
            {"case_identifier": "last_day", "notified_date": date(2026, 11, 30)},
        ]
    )
    kept = cases_in_window(frame, date(2026, 11, 1), 12)
    assert sorted(kept["case_identifier"]) == ["inside", "last_day"]


# --- the multiple testing correction -----------------------------------------------------------------

def test_the_correction_leaves_a_single_test_alone():
    assert benjamini_hochberg_adjusted_p_values(numpy.array([0.03]))[0] == pytest.approx(0.03)


def test_the_correction_raises_p_values_when_many_tests_are_run():
    raw = numpy.array([0.01, 0.02, 0.03, 0.04, 0.05])
    adjusted = benjamini_hochberg_adjusted_p_values(raw)
    assert all(adjusted >= raw)
    assert adjusted[0] == pytest.approx(0.05)


def test_the_adjusted_values_never_decrease():
    raw = numpy.array([0.001, 0.2, 0.01, 0.9, 0.04])
    adjusted = benjamini_hochberg_adjusted_p_values(raw)
    ordered = adjusted[numpy.argsort(raw)]
    assert list(ordered) == sorted(ordered)
    assert all(adjusted <= 1.0)


@pytest.mark.parametrize(
    "z_score, adjusted_p_value, expected",
    [
        (2.5, 0.005, "HOT_99"), (2.0, 0.03, "HOT_95"), (1.7, 0.08, "HOT_90"),
        (1.5, 0.20, "NOT_SIGNIFICANT"),
        (-2.5, 0.005, "COLD_99"), (-2.0, 0.03, "COLD_95"), (-1.7, 0.08, "COLD_90"),
        (-1.5, 0.20, "NOT_SIGNIFICANT"),
    ],
)
def test_the_classification_boundaries(z_score, adjusted_p_value, expected):
    assert classify_hotspot(z_score, adjusted_p_value) == expected


# --- hotspots ------------------------------------------------------------------------------------------

def test_a_village_with_a_planted_cluster_is_not_classified_cold(
    study_area, spatial_configuration
):
    """What Gi* can actually promise about a village holding a cluster.

    A single village with a tight cluster is not necessarily a hotspot, because Gi* asks whether
    a village *together with its neighbours* is unusual. A cluster in one village surrounded by
    sparse ones can leave the neighbourhood ordinary. What must never happen is that such a
    village reads as cold. See docs/assumptions.md.
    """
    village_frame, case_frame = study_area
    counts = case_frame["village_code"].value_counts().to_dict()
    results = detect_hotspots(
        village_frame, counts, spatial_configuration.hotspots,
        spatial_configuration.projected_coordinate_system, 1.0,
    )
    classification_for = {result.village_code: result for result in results}

    planted = case_frame[case_frame["planted_cluster_number"].notna()]
    for _, cluster_cases in planted.groupby("planted_cluster_number"):
        holding_village = cluster_cases["village_code"].value_counts().index[0]
        result = classification_for[str(holding_village)]
        assert not result.hotspot_classification.startswith("COLD"), (
            f"village {holding_village} holds a planted cluster but reads "
            f"{result.hotspot_classification}"
        )
        assert result.getis_ord_gi_star_z_score > 0


def test_no_hotspots_are_invented_when_there_is_no_spatial_structure(
    study_area_without_clusters, spatial_configuration
):
    """The test that matters most: the method must not manufacture hotspots.

    Fifty datasets where cases fall purely by population share, with no spatial pattern at all.
    Without the multiple-testing correction, two hundred villages tested at five per cent would
    hand back about ten false hotspots every time.
    """
    village_frame, _ = study_area_without_clusters
    random_generator = numpy.random.default_rng(7)
    population_share = village_frame["population"] / village_frame["population"].sum()

    hot_shares = []
    for _ in range(50):
        draw = random_generator.multinomial(449, population_share)
        counts = {str(code): int(count) for code, count in zip(village_frame["village_code"], draw)}
        results = detect_hotspots(
            village_frame, counts, spatial_configuration.hotspots,
            spatial_configuration.projected_coordinate_system, 1.0,
        )
        hot_count = sum(
            1 for result in results if result.hotspot_classification in ("HOT_95", "HOT_99")
        )
        hot_shares.append(hot_count / len(results))

    assert numpy.mean(hot_shares) < 0.05, (
        f"mean false hotspot share was {numpy.mean(hot_shares):.1%}"
    )


def test_the_same_seed_gives_the_same_hotspots(study_area, spatial_configuration):
    village_frame, case_frame = study_area
    counts = case_frame["village_code"].value_counts().to_dict()
    first = detect_hotspots(
        village_frame, counts, spatial_configuration.hotspots,
        spatial_configuration.projected_coordinate_system, 1.0,
    )
    second = detect_hotspots(
        village_frame, counts, spatial_configuration.hotspots,
        spatial_configuration.projected_coordinate_system, 1.0,
    )
    assert [r.hotspot_classification for r in first] == [r.hotspot_classification for r in second]
    assert [r.getis_ord_gi_star_z_score for r in first] == [
        r.getis_ord_gi_star_z_score for r in second
    ]


def test_every_village_gets_a_classification(study_area, spatial_configuration):
    village_frame, case_frame = study_area
    counts = case_frame["village_code"].value_counts().to_dict()
    results = detect_hotspots(
        village_frame, counts, spatial_configuration.hotspots,
        spatial_configuration.projected_coordinate_system, 1.0,
    )
    assert len(results) == len(village_frame)
    assert {r.village_code for r in results} == set(village_frame["village_code"].astype(str))


def test_a_village_with_no_cases_still_gets_a_smoothed_rate(study_area, spatial_configuration):
    """Smoothing means a silent village reads as its area's level, not as a zero."""
    village_frame, _ = study_area
    results = detect_hotspots(
        village_frame, {}, spatial_configuration.hotspots,
        spatial_configuration.projected_coordinate_system, 1.0,
    )
    assert all(result.case_count_in_window == 0 for result in results)
    assert all(result.smoothed_case_rate_per_thousand == 0.0 for result in results)
