"""Finding groups of TB cases that sit unusually close together. Section 8.5.

HDBSCAN is used rather than a fixed-radius method because case density is not the same across
the study area: a radius that finds real groups in a dense block would join half a sparse one
into a single cluster. HDBSCAN varies its own radius by local density, so one setting works
across both.

A cluster here is a flag shown beside a village's score, never an input to it. Keeping it out of
the score is what lets the score stay explainable as a weighted sum of six named indicators.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import geopandas
import numpy
import pandas
from sklearn.cluster import HDBSCAN

from .configuration import ClusteringConfiguration

NOISE_LABEL = -1


@dataclass
class CaseCluster:
    cluster_number: int
    case_count: int
    member_village_codes: list[str]
    case_count_by_village: dict[str, int]
    centre_longitude: float
    centre_latitude: float
    earliest_notified_date: date | None
    latest_notified_date: date | None

    @property
    def village_count(self) -> int:
        return len(self.member_village_codes)


@dataclass
class ClusteringResult:
    labels: numpy.ndarray = field(default_factory=lambda: numpy.array([]))
    clusters: list[CaseCluster] = field(default_factory=list)

    @property
    def cluster_count(self) -> int:
        return len(self.clusters)


def detect_case_clusters(
    case_frame: pandas.DataFrame,
    configuration: ClusteringConfiguration,
    projected_coordinate_system: int,
) -> ClusteringResult:
    """Group the cases given to it. `case_frame` needs village_code, notified_date, longitude, latitude.

    The returned labels line up with the rows of `case_frame`, with -1 for a case that belongs to
    no cluster.
    """
    if case_frame.empty:
        return ClusteringResult(labels=numpy.array([], dtype=int), clusters=[])

    projected_points = geopandas.GeoSeries(
        geopandas.points_from_xy(
            case_frame["longitude"].astype(float), case_frame["latitude"].astype(float)
        ),
        crs="EPSG:4326",
    ).to_crs(f"EPSG:{projected_coordinate_system}")
    coordinates = numpy.column_stack([projected_points.x.to_numpy(), projected_points.y.to_numpy()])

    if len(coordinates) < configuration.min_cluster_size:
        return ClusteringResult(labels=numpy.full(len(coordinates), NOISE_LABEL), clusters=[])

    clusterer = HDBSCAN(
        min_cluster_size=configuration.min_cluster_size,
        min_samples=configuration.min_samples,
        cluster_selection_epsilon=configuration.cluster_selection_epsilon_metres,
        cluster_selection_method=configuration.cluster_selection_method,
        allow_single_cluster=configuration.allow_single_cluster,
        copy=True,
    )
    clusterer.fit(coordinates)

    if configuration.flat_clustering == "dbscan_at_cut":
        # Take the flat clustering out of the fitted hierarchy at one density, rather than
        # letting the tree choose. The tree's own selection follows varying density, which is
        # right when clusters are genuinely of different densities but wrong here: the thing it
        # reads as a denser region is a populous village, so it returns regional groups fifteen
        # kilometres across. Cutting at one distance asks the question the programme is actually
        # asking, which is whether cases sit unusually close together.
        labels = clusterer.dbscan_clustering(
            cut_distance=configuration.cut_distance_metres,
            min_cluster_size=configuration.min_cluster_size,
        )
    else:
        labels = clusterer.labels_
    labels = numpy.asarray(labels, dtype=int)

    clusters = _summarise_clusters(
        case_frame, labels, coordinates, projected_coordinate_system
    )
    return ClusteringResult(labels=labels, clusters=clusters)


def _summarise_clusters(
    case_frame: pandas.DataFrame,
    labels: numpy.ndarray,
    coordinates: numpy.ndarray,
    projected_coordinate_system: int,
) -> list[CaseCluster]:
    frame = case_frame.reset_index(drop=True).copy()
    frame["cluster_label"] = labels
    notified_dates = pandas.to_datetime(frame["notified_date"])

    clusters: list[CaseCluster] = []
    # Numbered from 1 in label order, so the same data always gives the same numbering.
    for cluster_number, label in enumerate(sorted(set(labels) - {NOISE_LABEL}), start=1):
        member_rows = frame[frame["cluster_label"] == label]
        member_positions = member_rows.index.to_numpy()
        centre_x, centre_y = coordinates[member_positions].mean(axis=0)
        centre_point = (
            geopandas.GeoSeries(
                geopandas.points_from_xy([centre_x], [centre_y]),
                crs=f"EPSG:{projected_coordinate_system}",
            )
            .to_crs("EPSG:4326")
            .iloc[0]
        )

        counts_by_village = (
            member_rows["village_code"].astype(str).value_counts().to_dict()
        )
        member_dates = notified_dates.loc[member_positions]

        clusters.append(
            CaseCluster(
                cluster_number=cluster_number,
                case_count=len(member_rows),
                member_village_codes=sorted(counts_by_village),
                case_count_by_village={code: int(count) for code, count in counts_by_village.items()},
                centre_longitude=float(centre_point.x),
                centre_latitude=float(centre_point.y),
                earliest_notified_date=member_dates.min().date() if not member_dates.empty else None,
                latest_notified_date=member_dates.max().date() if not member_dates.empty else None,
            )
        )
    return clusters


def cases_in_window(
    case_frame: pandas.DataFrame, reporting_month: date, window_months: int
) -> pandas.DataFrame:
    """Keep the cases notified in the window ending at the reporting month."""
    from ..indicators.calculation import last_day_of_month, window_months as month_list

    months = month_list(reporting_month, window_months)
    window_start = months[0]
    window_end = last_day_of_month(months[-1])

    notified_dates = pandas.to_datetime(case_frame["notified_date"]).dt.date
    return case_frame[(notified_dates >= window_start) & (notified_dates <= window_end)].copy()
