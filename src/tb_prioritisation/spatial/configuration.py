"""Reading config/spatial.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ClusteringConfiguration:
    min_cluster_size: int
    min_samples: int
    cluster_selection_epsilon_metres: float
    cluster_selection_method: str
    allow_single_cluster: bool
    flat_clustering: str = "dbscan_at_cut"
    cut_distance_metres: float = 900.0


@dataclass(frozen=True)
class HotspotConfiguration:
    neighbour_count: int
    permutations: int
    false_discovery_rate: float
    random_seed: int


@dataclass(frozen=True)
class SpatialConfiguration:
    projected_coordinate_system: int
    case_window_months: int
    clustering: ClusteringConfiguration
    hotspots: HotspotConfiguration


def load_spatial_configuration(project_root: Path = Path(".")) -> SpatialConfiguration:
    content = yaml.safe_load(
        (project_root / "config" / "spatial.yaml").read_text(encoding="utf-8")
    )
    return SpatialConfiguration(
        projected_coordinate_system=int(content["projected_coordinate_system"]),
        case_window_months=int(content["case_window_months"]),
        clustering=ClusteringConfiguration(
            min_cluster_size=int(content["clustering"]["min_cluster_size"]),
            min_samples=int(content["clustering"]["min_samples"]),
            cluster_selection_epsilon_metres=float(
                content["clustering"]["cluster_selection_epsilon_metres"]
            ),
            cluster_selection_method=str(content["clustering"]["cluster_selection_method"]),
            allow_single_cluster=bool(content["clustering"]["allow_single_cluster"]),
            flat_clustering=str(content["clustering"].get("flat_clustering", "dbscan_at_cut")),
            cut_distance_metres=float(content["clustering"].get("cut_distance_metres", 900.0)),
        ),
        hotspots=HotspotConfiguration(
            neighbour_count=int(content["hotspots"]["neighbour_count"]),
            permutations=int(content["hotspots"]["permutations"]),
            false_discovery_rate=float(content["hotspots"]["false_discovery_rate"]),
            random_seed=int(content["hotspots"]["random_seed"]),
        ),
    )
