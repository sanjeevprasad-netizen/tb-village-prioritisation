"""An invented study area for the spatial tests, built to the density of the real one.

The real study area holds 200 villages over about 4,900 km² with roughly 450 cases a year, and
planted clusters with a spread of 400 to 600 m. The fixture reproduces those numbers, because
clustering behaviour depends on exactly that ratio: a fixture with tidy, well-separated clusters
would pass settings that fail on real data.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy
import pandas
import pytest

VILLAGE_GRID_SIZE = 14          # 14 x 14 = 196 villages
VILLAGE_SPACING_DEGREES = 0.045  # about 5 km
WESTERN_LONGITUDE = 85.0
SOUTHERN_LATITUDE = 23.0
BACKGROUND_CASE_COUNT = 361
PLANTED_CLUSTER_SIZES = (35, 25, 18, 10)
PLANTED_SPREAD_DEGREES = 0.0045  # about 500 m


def build_village_frame(random_generator: numpy.random.Generator) -> pandas.DataFrame:
    rows = []
    for column_index in range(VILLAGE_GRID_SIZE):
        for row_index in range(VILLAGE_GRID_SIZE):
            sequence = len(rows)
            rows.append(
                {
                    "village_code": f"{500000 + sequence}",
                    "population": int(random_generator.integers(200, 5000)),
                    "longitude": WESTERN_LONGITUDE + column_index * VILLAGE_SPACING_DEGREES,
                    "latitude": SOUTHERN_LATITUDE + row_index * VILLAGE_SPACING_DEGREES,
                }
            )
    return pandas.DataFrame(rows)


def build_case_frame(
    village_frame: pandas.DataFrame,
    random_generator: numpy.random.Generator,
    with_planted_clusters: bool = True,
) -> pandas.DataFrame:
    """Background cases spread by population, plus four tight planted clusters."""
    population_share = village_frame["population"] / village_frame["population"].sum()
    background_counts = random_generator.multinomial(BACKGROUND_CASE_COUNT, population_share)

    rows = []
    for position, count in enumerate(background_counts):
        village = village_frame.iloc[position]
        for _ in range(int(count)):
            rows.append(
                {
                    "case_identifier": f"background-{len(rows):05d}",
                    "village_code": str(village["village_code"]),
                    "notified_date": date(2026, 5, 1) + timedelta(days=int(random_generator.integers(0, 200))),
                    # Spread across the village's own patch of ground.
                    "longitude": village["longitude"] + random_generator.uniform(-0.02, 0.02),
                    "latitude": village["latitude"] + random_generator.uniform(-0.02, 0.02),
                    "planted_cluster_number": None,
                }
            )

    if with_planted_clusters:
        # Four villages far apart, two in each half of the grid.
        chosen_positions = [30, 80, 120, 170]
        for cluster_number, (position, size) in enumerate(
            zip(chosen_positions, PLANTED_CLUSTER_SIZES), start=1
        ):
            village = village_frame.iloc[position]
            for _ in range(size):
                rows.append(
                    {
                        "case_identifier": f"planted-{cluster_number}-{len(rows):05d}",
                        "village_code": str(village["village_code"]),
                        "notified_date": date(2026, 8, 1) + timedelta(days=int(random_generator.integers(0, 90))),
                        "longitude": village["longitude"]
                        + random_generator.normal(0, PLANTED_SPREAD_DEGREES),
                        "latitude": village["latitude"]
                        + random_generator.normal(0, PLANTED_SPREAD_DEGREES),
                        "planted_cluster_number": str(cluster_number),
                    }
                )

    return pandas.DataFrame(rows)


@pytest.fixture(scope="module")
def study_area():
    random_generator = numpy.random.default_rng(11)
    village_frame = build_village_frame(random_generator)
    case_frame = build_case_frame(village_frame, random_generator)
    return village_frame, case_frame


@pytest.fixture(scope="module")
def study_area_without_clusters():
    random_generator = numpy.random.default_rng(11)
    village_frame = build_village_frame(random_generator)
    case_frame = build_case_frame(village_frame, random_generator, with_planted_clusters=False)
    return village_frame, case_frame
