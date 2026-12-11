"""Finding villages whose case rate, together with their neighbours', is unusually high. Section 8.6.

Getis-Ord Gi* asks a different question from clustering. Clustering looks at where individual
cases fall; Gi* looks at whether a village and the villages around it carry more burden than the
study area as a whole. A village can be a hotspot without holding any tight cluster, and a cluster
can sit inside a village that is otherwise unremarkable.

Two choices are worth stating. The rate is smoothed first, by the same method as section 8.2,
because a village of sixty people with one case would otherwise dominate every neighbourhood it
touches. And the p-values are corrected for multiple testing, because running two hundred tests
at the five per cent level would hand back about ten false hotspots and no way to tell which.
"""

from __future__ import annotations

from dataclasses import dataclass

import geopandas
import numpy
import pandas
from esda.getisord import G_Local
from libpysal.weights import KNN, fill_diagonal

from ..indicators.smoothing import smooth_rate
from .configuration import HotspotConfiguration

NOT_SIGNIFICANT = "NOT_SIGNIFICANT"


@dataclass
class VillageHotspot:
    village_code: str
    case_count_in_window: int
    smoothed_case_rate_per_thousand: float
    getis_ord_gi_star_z_score: float
    permutation_p_value: float
    fdr_adjusted_p_value: float
    hotspot_classification: str


def benjamini_hochberg_adjusted_p_values(p_values: numpy.ndarray) -> numpy.ndarray:
    """Adjust p-values for having run many tests at once.

    Without this, two hundred villages tested at the five per cent level produce about ten
    villages that look significant purely by chance, which is enough to send staff to the wrong
    places. The Benjamini-Hochberg step scales each p-value by how far down the sorted list it
    sits, then enforces that the adjusted values never decrease.
    """
    p_values = numpy.asarray(p_values, dtype=float)
    test_count = len(p_values)
    if test_count == 0:
        return p_values

    ascending_order = numpy.argsort(p_values)
    sorted_p_values = p_values[ascending_order]
    ranks = numpy.arange(1, test_count + 1)

    scaled = sorted_p_values * test_count / ranks
    # Walking back from the largest keeps the adjusted values from decreasing.
    adjusted_sorted = numpy.minimum.accumulate(scaled[::-1])[::-1]
    adjusted_sorted = numpy.clip(adjusted_sorted, 0.0, 1.0)

    adjusted = numpy.empty(test_count, dtype=float)
    adjusted[ascending_order] = adjusted_sorted
    return adjusted


def classify_hotspot(z_score: float, adjusted_p_value: float) -> str:
    """Turn a z-score and an adjusted p-value into one of the seven classifications."""
    if numpy.isnan(z_score) or numpy.isnan(adjusted_p_value):
        return NOT_SIGNIFICANT
    direction = "HOT" if z_score > 0 else "COLD"
    if z_score == 0:
        return NOT_SIGNIFICANT
    for confidence, threshold in (("99", 0.01), ("95", 0.05), ("90", 0.10)):
        if adjusted_p_value < threshold:
            return f"{direction}_{confidence}"
    return NOT_SIGNIFICANT


def smoothed_case_rates(
    village_frame: pandas.DataFrame,
    case_counts: dict[str, int],
    rate_prior_strength_thousand_people: float,
) -> pandas.Series:
    """The case rate per thousand for every village, smoothed towards the study area's rate.

    The study area rate is used as the prior rather than the block rate, because Gi* compares
    every village against the whole area and a per-block prior would bake block differences into
    the values being compared.
    """
    populations_in_thousands = village_frame["population"].astype(float) / 1000.0
    counts = village_frame["village_code"].astype(str).map(lambda code: case_counts.get(code, 0))

    total_cases = float(counts.sum())
    total_thousands = float(populations_in_thousands.sum())
    study_area_rate = total_cases / total_thousands if total_thousands else 0.0

    return pandas.Series(
        [
            smooth_rate(
                float(case_count), float(thousands), study_area_rate,
                rate_prior_strength_thousand_people,
            )
            for case_count, thousands in zip(counts, populations_in_thousands)
        ],
        index=village_frame.index,
    )


def detect_hotspots(
    village_frame: pandas.DataFrame,
    case_counts: dict[str, int],
    configuration: HotspotConfiguration,
    projected_coordinate_system: int,
    rate_prior_strength_thousand_people: float = 1.0,
) -> list[VillageHotspot]:
    """Classify every village. `village_frame` needs village_code, population, longitude, latitude."""
    if len(village_frame) <= configuration.neighbour_count:
        return []

    village_frame = village_frame.reset_index(drop=True)
    rates = smoothed_case_rates(
        village_frame, case_counts, rate_prior_strength_thousand_people
    )

    projected_points = geopandas.GeoSeries(
        geopandas.points_from_xy(
            village_frame["longitude"].astype(float), village_frame["latitude"].astype(float)
        ),
        crs="EPSG:4326",
    ).to_crs(f"EPSG:{projected_coordinate_system}")
    coordinates = numpy.column_stack([projected_points.x.to_numpy(), projected_points.y.to_numpy()])

    # Nearest-neighbour weights guarantee every village has neighbours, which a distance band
    # does not: a village on the edge of the study area could otherwise end up with none.
    weights = KNN.from_array(coordinates, k=configuration.neighbour_count)
    # Gi* includes the village itself. Setting the self-weight before row-standardising says so
    # explicitly, instead of leaving the library to infer it from the shape of the matrix.
    weights = fill_diagonal(weights, 1.0)
    weights.transform = "R"

    statistic = G_Local(
        rates.to_numpy(dtype=float),
        weights,
        star=True,
        permutations=configuration.permutations,
        seed=configuration.random_seed,
        # Two-sided: the question is whether a neighbourhood is unusual, in either direction,
        # and the sign of the z-score then says which. This is the convention hotspot maps use,
        # and it is the more conservative of the two, which matters for a tool whose output
        # sends people to villages. The library's current default is one-sided and is being
        # changed in its next major release, so it is stated here rather than inherited.
        alternative="two-sided",
    )

    z_scores = numpy.asarray(statistic.Zs, dtype=float)
    permutation_p_values = numpy.asarray(statistic.p_sim, dtype=float)
    adjusted_p_values = benjamini_hochberg_adjusted_p_values(permutation_p_values)

    counts = village_frame["village_code"].astype(str).map(lambda code: case_counts.get(code, 0))
    return [
        VillageHotspot(
            village_code=str(village_frame["village_code"].iloc[position]),
            case_count_in_window=int(counts.iloc[position]),
            smoothed_case_rate_per_thousand=float(rates.iloc[position]),
            getis_ord_gi_star_z_score=float(z_scores[position]),
            permutation_p_value=float(permutation_p_values[position]),
            fdr_adjusted_p_value=float(adjusted_p_values[position]),
            hotspot_classification=classify_hotspot(
                z_scores[position], adjusted_p_values[position]
            ),
        )
        for position in range(len(village_frame))
    ]
