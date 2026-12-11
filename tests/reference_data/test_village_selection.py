"""Tests for the connected village selection, using a synthetic grid of square villages."""

from __future__ import annotations

import geopandas
import pytest
from shapely.geometry import box

from tools.reference_data_preparation.village_selection import (
    SelectionError,
    build_neighbour_graph,
    choose_border_seed_pair,
    count_connected_components,
    grow_from_seed,
    select_connected_villages,
)

TOUCH_TOLERANCE_METRES = 1.0


def build_grid_frame(
    column_count: int, row_count: int, first_district_columns: int, horizontal_gap: float = 0.0
) -> geopandas.GeoDataFrame:
    """Return a grid of unit square villages split into two districts by column.

    A horizontal gap can be inserted between the two districts to simulate boundaries that do not
    meet.
    """
    rows = []
    for column_index in range(column_count):
        for row_index in range(row_count):
            in_first_district = column_index < first_district_columns
            horizontal_offset = 0.0 if in_first_district else horizontal_gap
            rows.append(
                {
                    "village_code": f"V{column_index:03d}{row_index:03d}",
                    "district_name": "Ranchi" if in_first_district else "Khunti",
                    "geometry": box(
                        column_index * 100.0 + horizontal_offset,
                        row_index * 100.0,
                        (column_index + 1) * 100.0 + horizontal_offset,
                        (row_index + 1) * 100.0,
                    ),
                }
            )
    return geopandas.GeoDataFrame(rows, geometry="geometry", crs="EPSG:32645")


def test_neighbour_graph_finds_the_four_sides_and_four_corners_of_a_square():
    frame = build_grid_frame(column_count=3, row_count=3, first_district_columns=3)
    neighbours = build_neighbour_graph(frame, "village_code", TOUCH_TOLERANCE_METRES)
    centre_identifier = "V001001"
    assert len(neighbours[centre_identifier]) == 8
    corner_identifier = "V000000"
    assert len(neighbours[corner_identifier]) == 3


def test_neighbour_graph_is_symmetric():
    frame = build_grid_frame(column_count=4, row_count=4, first_district_columns=4)
    neighbours = build_neighbour_graph(frame, "village_code", TOUCH_TOLERANCE_METRES)
    for identifier, neighbour_identifiers in neighbours.items():
        for neighbour_identifier in neighbour_identifiers:
            assert identifier in neighbours[neighbour_identifier]


def test_seed_pair_sits_on_the_border_and_is_the_same_on_every_run():
    frame = build_grid_frame(column_count=6, row_count=4, first_district_columns=3)
    neighbours = build_neighbour_graph(frame, "village_code", TOUCH_TOLERANCE_METRES)
    first_result = choose_border_seed_pair(
        frame, neighbours, "village_code", "district_name", "Ranchi", "Khunti"
    )
    second_result = choose_border_seed_pair(
        frame, neighbours, "village_code", "district_name", "Ranchi", "Khunti"
    )
    assert first_result == second_result

    first_seed, second_seed = first_result
    assert first_seed.startswith("V002")  # last column of the first district
    assert second_seed.startswith("V003")  # first column of the second district
    assert second_seed in neighbours[first_seed]


def test_growing_from_a_seed_stays_inside_its_district_and_stops_at_the_wanted_count():
    frame = build_grid_frame(column_count=20, row_count=12, first_district_columns=10)
    neighbours = build_neighbour_graph(frame, "village_code", TOUCH_TOLERANCE_METRES)
    district_of = dict(zip(frame["village_code"], frame["district_name"]))

    collected = grow_from_seed("V009005", neighbours, district_of, "Ranchi", wanted_count=100)

    assert len(collected) == 100
    assert all(district_of[identifier] == "Ranchi" for identifier in collected)
    assert count_connected_components(collected, neighbours) == 1


def test_selection_returns_one_connected_group_of_two_hundred_villages():
    frame = build_grid_frame(column_count=24, row_count=10, first_district_columns=12)

    selected_identifiers, neighbours = select_connected_villages(
        frame,
        identifier_column="village_code",
        district_column="district_name",
        district_names=("Ranchi", "Khunti"),
        villages_per_district=100,
        touch_tolerance_metres=TOUCH_TOLERANCE_METRES,
    )

    assert len(selected_identifiers) == 200
    assert count_connected_components(selected_identifiers, neighbours) == 1

    district_of = dict(zip(frame["village_code"], frame["district_name"]))
    counts_per_district = {"Ranchi": 0, "Khunti": 0}
    for identifier in selected_identifiers:
        counts_per_district[district_of[identifier]] += 1
    assert counts_per_district == {"Ranchi": 100, "Khunti": 100}


def test_selection_is_deterministic():
    frame = build_grid_frame(column_count=24, row_count=10, first_district_columns=12)
    first_selection, _ = select_connected_villages(
        frame, "village_code", "district_name", ("Ranchi", "Khunti"), 100, TOUCH_TOLERANCE_METRES
    )
    second_selection, _ = select_connected_villages(
        frame, "village_code", "district_name", ("Ranchi", "Khunti"), 100, TOUCH_TOLERANCE_METRES
    )
    assert first_selection == second_selection


def test_selection_fails_loudly_when_the_districts_do_not_touch():
    frame = build_grid_frame(
        column_count=24, row_count=10, first_district_columns=12, horizontal_gap=500.0
    )
    with pytest.raises(SelectionError, match="touches a village"):
        select_connected_villages(
            frame, "village_code", "district_name", ("Ranchi", "Khunti"), 100, TOUCH_TOLERANCE_METRES
        )


def test_selection_fails_loudly_when_a_district_is_too_small():
    frame = build_grid_frame(column_count=10, row_count=4, first_district_columns=5)
    with pytest.raises(SelectionError, match="villages could be reached"):
        select_connected_villages(
            frame, "village_code", "district_name", ("Ranchi", "Khunti"), 100, TOUCH_TOLERANCE_METRES
        )


def test_connected_components_counts_separate_groups():
    frame = build_grid_frame(column_count=6, row_count=1, first_district_columns=6)
    neighbours = build_neighbour_graph(frame, "village_code", TOUCH_TOLERANCE_METRES)
    far_apart = ["V000000", "V005000"]
    assert count_connected_components(far_apart, neighbours) == 2
    adjacent = ["V000000", "V001000"]
    assert count_connected_components(adjacent, neighbours) == 1
