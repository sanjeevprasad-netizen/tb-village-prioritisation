"""Tests for assembling Overpass geometry and for building Voronoi village boundaries."""

from __future__ import annotations

import geopandas
import pytest
from shapely.geometry import Point, box

from tools.reference_data_preparation.overpass_geometry import (
    build_area_from_relation_members,
    point_from_element,
)
from tools.reference_data_preparation.village_selection import (
    build_neighbour_graph,
    count_connected_components,
)
from tools.reference_data_preparation.voronoi_boundaries import build_voronoi_village_boundaries

PROJECTED_COORDINATE_SYSTEM = 32645


def relation_element_for_square(side_length: float) -> dict:
    """An Overpass relation whose four member ways form one square ring."""
    corners = [
        (0.0, 0.0),
        (side_length, 0.0),
        (side_length, side_length),
        (0.0, side_length),
        (0.0, 0.0),
    ]
    members = []
    for start_corner, end_corner in zip(corners, corners[1:]):
        members.append(
            {
                "type": "way",
                "role": "outer",
                "geometry": [
                    {"lon": start_corner[0], "lat": start_corner[1]},
                    {"lon": end_corner[0], "lat": end_corner[1]},
                ],
            }
        )
    return {"type": "relation", "id": 1, "members": members, "tags": {"name": "Test area"}}


def test_relation_members_are_stitched_into_a_polygon():
    area = build_area_from_relation_members(relation_element_for_square(10.0))
    assert area is not None
    assert area.geom_type == "MultiPolygon"
    assert area.area == pytest.approx(100.0)


def test_a_relation_with_a_hole_loses_the_hole_area():
    element = relation_element_for_square(10.0)
    inner_corners = [(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0), (2.0, 2.0)]
    for start_corner, end_corner in zip(inner_corners, inner_corners[1:]):
        element["members"].append(
            {
                "type": "way",
                "role": "inner",
                "geometry": [
                    {"lon": start_corner[0], "lat": start_corner[1]},
                    {"lon": end_corner[0], "lat": end_corner[1]},
                ],
            }
        )
    area = build_area_from_relation_members(element)
    assert area.area == pytest.approx(96.0)


def test_an_unclosed_relation_returns_nothing_rather_than_a_wrong_shape():
    element = relation_element_for_square(10.0)
    element["members"] = element["members"][:2]
    assert build_area_from_relation_members(element) is None


def test_point_is_read_from_a_node_and_from_a_way_centre():
    assert point_from_element({"lat": 23.0, "lon": 85.0}) == Point(85.0, 23.0)
    assert point_from_element({"center": {"lat": 23.0, "lon": 85.0}}) == Point(85.0, 23.0)
    assert point_from_element({"type": "way"}) is None


def build_point_frame_in_two_blocks() -> tuple[geopandas.GeoDataFrame, geopandas.GeoDataFrame]:
    """Nine village points spread over two blocks that share an edge."""
    block_frame = geopandas.GeoDataFrame(
        [
            {"block_code": "B1", "geometry": box(0, 0, 3000, 3000)},
            {"block_code": "B2", "geometry": box(3000, 0, 6000, 3000)},
        ],
        geometry="geometry",
        crs=f"EPSG:{PROJECTED_COORDINATE_SYSTEM}",
    )
    point_rows = []
    for column_index in range(6):
        for row_index in range(3):
            centre_x = column_index * 1000.0 + 500.0
            centre_y = row_index * 1000.0 + 500.0
            point_rows.append(
                {
                    "village_code": f"V{column_index}{row_index}",
                    "block_code": "B1" if centre_x < 3000 else "B2",
                    "geometry": Point(centre_x, centre_y),
                }
            )
    point_frame = geopandas.GeoDataFrame(
        point_rows, geometry="geometry", crs=f"EPSG:{PROJECTED_COORDINATE_SYSTEM}"
    )
    return point_frame, block_frame


def test_every_village_gets_a_cell_that_contains_its_own_point():
    point_frame, block_frame = build_point_frame_in_two_blocks()
    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, PROJECTED_COORDINATE_SYSTEM
    )
    assert len(boundary_frame) == len(point_frame)
    for row in boundary_frame.itertuples():
        assert row.geometry.contains(row.centre_point)


def test_cells_cover_their_block_without_overlapping():
    point_frame, block_frame = build_point_frame_in_two_blocks()
    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, PROJECTED_COORDINATE_SYSTEM
    )
    total_cell_area = boundary_frame.geometry.area.sum()
    total_block_area = block_frame.geometry.area.sum()
    assert total_cell_area == pytest.approx(total_block_area, rel=1e-6)

    combined_area = boundary_frame.geometry.union_all().area
    assert combined_area == pytest.approx(total_cell_area, rel=1e-6)


def test_cells_on_either_side_of_a_block_border_still_touch():
    point_frame, block_frame = build_point_frame_in_two_blocks()
    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, PROJECTED_COORDINATE_SYSTEM
    )
    neighbours = build_neighbour_graph(boundary_frame, "village_code", 1.0)
    assert "V30" in neighbours["V20"]
    assert count_connected_components(list(boundary_frame["village_code"]), neighbours) == 1


def test_boundaries_are_marked_as_voronoi():
    point_frame, block_frame = build_point_frame_in_two_blocks()
    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, PROJECTED_COORDINATE_SYSTEM
    )
    assert set(boundary_frame["boundary_source"]) == {"voronoi"}


def test_absorbing_cells_without_data_leaves_no_holes_in_the_map():
    """The ground of a dropped village must go to a neighbour, not disappear."""
    import pandas

    from tools.reference_data_preparation.voronoi_boundaries import (
        absorb_cells_without_census_data,
    )

    point_frame, block_frame = build_point_frame_in_two_blocks()
    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, PROJECTED_COORDINATE_SYSTEM
    )
    area_before = boundary_frame.geometry.area.sum()

    # Drop every village in the middle column, which would otherwise split the map in two.
    keep_row = pandas.Series(
        [not code.startswith("V2") for code in boundary_frame["village_code"]]
    )
    absorbed_frame = absorb_cells_without_census_data(
        boundary_frame, keep_row, PROJECTED_COORDINATE_SYSTEM
    )

    assert len(absorbed_frame) == int(keep_row.sum())
    assert absorbed_frame.geometry.area.sum() == pytest.approx(area_before, rel=1e-6)
    assert not any(code.startswith("V2") for code in absorbed_frame["village_code"])


def test_the_map_stays_connected_after_absorbing():
    import pandas

    from tools.reference_data_preparation.voronoi_boundaries import (
        absorb_cells_without_census_data,
    )

    point_frame, block_frame = build_point_frame_in_two_blocks()
    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, PROJECTED_COORDINATE_SYSTEM
    )
    keep_row = pandas.Series(
        [not code.startswith("V2") for code in boundary_frame["village_code"]]
    )
    absorbed_frame = absorb_cells_without_census_data(
        boundary_frame, keep_row, PROJECTED_COORDINATE_SYSTEM
    )

    neighbours = build_neighbour_graph(absorbed_frame, "village_code", 1.0)
    assert count_connected_components(list(absorbed_frame["village_code"]), neighbours) == 1


def test_a_block_that_loses_every_village_has_its_ground_given_away():
    import pandas

    from tools.reference_data_preparation.voronoi_boundaries import (
        absorb_cells_without_census_data,
    )

    point_frame, block_frame = build_point_frame_in_two_blocks()
    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, PROJECTED_COORDINATE_SYSTEM
    )
    area_before = boundary_frame.geometry.area.sum()

    # Block B2 loses all of its villages.
    keep_row = pandas.Series([code != "B2" for code in boundary_frame["block_code"]])
    absorbed_frame = absorb_cells_without_census_data(
        boundary_frame, keep_row, PROJECTED_COORDINATE_SYSTEM
    )

    assert set(absorbed_frame["block_code"]) == {"B1"}
    assert absorbed_frame.geometry.area.sum() == pytest.approx(area_before, rel=1e-6)
