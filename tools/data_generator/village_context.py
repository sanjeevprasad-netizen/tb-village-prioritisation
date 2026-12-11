"""Reading the reference data and working out each village's hidden risk.

Hidden risk is the one quantity every generated measure follows from. It is never written to a
file: the point of the exercise is that the scoring method has to recover the pattern from the
observable indicators alone.
"""

from __future__ import annotations

from dataclasses import dataclass

import geopandas
import numpy
import pandas
import pyproj
from shapely.strtree import STRtree

from .configuration import GenerationConfiguration, GeneratorInputError


@dataclass
class VillageContext:
    """Everything the generator needs about the study villages, in one place.

    The geometry is projected, because cases have to be placed and measured in metres. Anything
    written to a file has to go back to longitude and latitude first, which is what
    `to_longitude_latitude` is for.
    """

    frame: geopandas.GeoDataFrame  # projected; one row per village, boundary as geometry
    hidden_risk: numpy.ndarray  # same order as frame
    to_geographic: object = None  # pyproj Transformer, projected -> geographic

    def to_longitude_latitude(self, point) -> tuple[float, float]:
        """Convert a projected point to the longitude and latitude written to the case files."""
        longitude, latitude = self.to_geographic.transform(point.x, point.y)
        return float(longitude), float(latitude)

    @property
    def village_codes(self) -> list[str]:
        return list(self.frame["village_code"])

    @property
    def populations(self) -> numpy.ndarray:
        return self.frame["population"].to_numpy(dtype=float)


def load_village_context(
    configuration: GenerationConfiguration, random_generator: numpy.random.Generator
) -> VillageContext:
    """Load the Phase 1 outputs and compute hidden risk for every village."""
    master_path = configuration.village_master_folder / "village_master.csv"
    boundaries_path = configuration.village_master_folder / "village_boundaries.geojson"
    facilities_path = configuration.health_facility_folder / "health_facilities.csv"

    for required_path in (master_path, boundaries_path, facilities_path):
        if not required_path.exists():
            raise GeneratorInputError(
                f"{required_path} does not exist. Run the reference data preparation first:\n"
                "    python -m tools.reference_data_preparation --census-population-file <path>"
            )

    master_frame = pandas.read_csv(master_path, dtype={"village_code": str})
    boundary_frame = geopandas.read_file(boundaries_path)
    boundary_frame["village_code"] = boundary_frame["village_code"].astype(str)
    facility_frame = pandas.read_csv(facilities_path)

    missing_boundaries = set(master_frame["village_code"]) - set(boundary_frame["village_code"])
    if missing_boundaries:
        raise GeneratorInputError(
            f"{len(missing_boundaries)} villages in village_master.csv have no boundary, "
            f"for example {sorted(missing_boundaries)[:3]}. The two files do not line up."
        )

    projected_crs = f"EPSG:{configuration.projected_coordinate_system}"
    combined_frame = boundary_frame.merge(
        master_frame.drop(columns=[c for c in ("village_name", "block_code") if c in boundary_frame]),
        on="village_code",
        how="inner",
    )
    combined_frame = combined_frame.sort_values("village_code").reset_index(drop=True)
    projected_frame = combined_frame.to_crs(projected_crs)

    facility_points = geopandas.GeoSeries(
        geopandas.points_from_xy(facility_frame["longitude"], facility_frame["latitude"]),
        crs=f"EPSG:{configuration.geographic_coordinate_system}",
    ).to_crs(projected_crs)

    centre_points = geopandas.GeoSeries(
        geopandas.points_from_xy(projected_frame["longitude"], projected_frame["latitude"]),
        crs=f"EPSG:{configuration.geographic_coordinate_system}",
    ).to_crs(projected_crs)
    projected_frame["centre_point"] = centre_points.values

    projected_frame["facility_distance_kilometres"] = _distance_to_nearest_facility(
        centre_points, facility_points
    )

    hidden_risk = _compute_hidden_risk(projected_frame, configuration, random_generator)
    to_geographic = pyproj.Transformer.from_crs(
        f"EPSG:{configuration.projected_coordinate_system}",
        f"EPSG:{configuration.geographic_coordinate_system}",
        always_xy=True,
    )
    return VillageContext(
        frame=projected_frame, hidden_risk=hidden_risk, to_geographic=to_geographic
    )


def _distance_to_nearest_facility(
    centre_points: geopandas.GeoSeries, facility_points: geopandas.GeoSeries
) -> numpy.ndarray:
    if facility_points.empty:
        raise GeneratorInputError("There are no health facilities, so distance cannot be computed.")
    facility_tree = STRtree(list(facility_points))
    distances = []
    for centre_point in centre_points:
        nearest_position = int(facility_tree.nearest(centre_point))
        distances.append(centre_point.distance(facility_points.iloc[nearest_position]) / 1000.0)
    return numpy.asarray(distances, dtype=float)


def _standardise(values: numpy.ndarray) -> numpy.ndarray:
    """Centre on the mean and divide by the spread, so weights are comparable."""
    spread = float(numpy.std(values))
    if spread == 0.0:
        return numpy.zeros_like(values, dtype=float)
    return (values - float(numpy.mean(values))) / spread


def _spatially_smooth_values(
    projected_frame: geopandas.GeoDataFrame, random_generator: numpy.random.Generator
) -> numpy.ndarray:
    """A random value per village, averaged with its neighbours' values.

    Smoothing is what makes risk come in patches rather than village by village, which is how
    real risk behaves and what gives the hotspot test something true to find.
    """
    raw_values = random_generator.normal(0.0, 1.0, len(projected_frame))
    geometries = list(projected_frame.geometry)
    spatial_index = STRtree(geometries)

    smoothed_values = numpy.empty(len(geometries), dtype=float)
    for position, geometry in enumerate(geometries):
        search_area = geometry.buffer(1.0)
        neighbour_positions = [
            int(candidate)
            for candidate in spatial_index.query(search_area)
            if int(candidate) != position and search_area.intersects(geometries[int(candidate)])
        ]
        smoothed_values[position] = float(
            numpy.mean(raw_values[[position, *neighbour_positions]])
        )
    return smoothed_values


def _compute_hidden_risk(
    projected_frame: geopandas.GeoDataFrame,
    configuration: GenerationConfiguration,
    random_generator: numpy.random.Generator,
) -> numpy.ndarray:
    weights = configuration.hidden_risk
    standardised_distance = _standardise(
        projected_frame["facility_distance_kilometres"].to_numpy(dtype=float)
    )
    standardised_tribe_share = _standardise(
        projected_frame["scheduled_tribe_population_percentage"].fillna(0.0).to_numpy(dtype=float)
    )
    smooth_values = _standardise(_spatially_smooth_values(projected_frame, random_generator))
    noise = random_generator.normal(0.0, weights.noise_standard_deviation, len(projected_frame))

    return (
        weights.facility_distance_weight * standardised_distance
        + weights.scheduled_tribe_share_weight * standardised_tribe_share
        + weights.spatially_smooth_weight * smooth_values
        + noise
    )
