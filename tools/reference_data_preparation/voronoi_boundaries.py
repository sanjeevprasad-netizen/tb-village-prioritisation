"""Building village boundary polygons from village points when real boundaries are not available.

Each village gets the area that is closer to it than to any other village (its Voronoi cell),
clipped to the block it belongs to. Cells are built across the whole study area at once, so cells
on either side of a block border both reach that border and still touch each other, which keeps
the neighbour graph connected across blocks and districts.

These polygons are approximations and are recorded as `boundary_source = voronoi`.
"""

from __future__ import annotations

import geopandas
import pandas
import shapely
from shapely.geometry import MultiPoint, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from .overpass_geometry import as_multi_polygon, repair_geometry

# How far beyond the study area the tessellation is extended, so that outer cells are closed.
EXTENSION_MARGIN_METRES = 50_000.0


def build_voronoi_village_boundaries(
    village_point_frame: geopandas.GeoDataFrame,
    block_frame: geopandas.GeoDataFrame,
    projected_coordinate_system: int,
) -> geopandas.GeoDataFrame:
    """Return the village frame with a `geometry` column holding one polygon per village.

    The input frame must have a point geometry and a `block_code` column. The output keeps the
    same rows and order, with any village whose cell is empty after clipping removed.
    """
    if village_point_frame.empty:
        raise ValueError("No village points were given, so no boundaries can be built.")

    projected_crs = f"EPSG:{projected_coordinate_system}"
    projected_points = village_point_frame.to_crs(projected_crs)
    projected_blocks = block_frame.to_crs(projected_crs)

    point_geometries = list(projected_points.geometry)
    minimum_x, minimum_y, maximum_x, maximum_y = projected_points.total_bounds
    extension_area = box(
        minimum_x - EXTENSION_MARGIN_METRES,
        minimum_y - EXTENSION_MARGIN_METRES,
        maximum_x + EXTENSION_MARGIN_METRES,
        maximum_y + EXTENSION_MARGIN_METRES,
    )

    # ordered=True is required: without it the cells come back in a different order from the
    # points that generated them, and every village would get the wrong polygon.
    cell_collection = shapely.voronoi_polygons(
        MultiPoint(point_geometries), extend_to=extension_area, ordered=True
    )
    cells = list(cell_collection.geoms)
    if len(cells) != len(point_geometries):
        raise ValueError(
            f"The tessellation produced {len(cells)} cells for {len(point_geometries)} villages. "
            "No boundaries have been written."
        )

    block_polygons = dict(zip(projected_blocks["block_code"], projected_blocks.geometry))

    clipped_geometries: list = []
    for point_geometry, cell_geometry, block_code in zip(
        point_geometries, cells, projected_points["block_code"]
    ):
        if not cell_geometry.contains(point_geometry):
            # A safety net for the ordering assumption above.
            raise ValueError(
                "A village point does not lie inside the cell it was given. "
                "No boundaries have been written."
            )
        block_polygon = block_polygons.get(block_code)
        clipped_cell = (
            cell_geometry if block_polygon is None else cell_geometry.intersection(block_polygon)
        )
        clipped_geometries.append(as_multi_polygon(repair_geometry(clipped_cell)))

    # The input frame's geometry column may be named something other than "geometry", so the
    # result is built explicitly rather than by assigning into a column of that name.
    attribute_frame = pandas.DataFrame(
        projected_points.drop(columns=projected_points.geometry.name)
    ).reset_index(drop=True)
    attribute_frame["centre_point"] = point_geometries
    attribute_frame["boundary_source"] = "voronoi"
    result_frame = geopandas.GeoDataFrame(
        attribute_frame,
        geometry=geopandas.GeoSeries(clipped_geometries, crs=projected_crs),
        crs=projected_crs,
    )

    usable_rows = result_frame.geometry.notna() & ~result_frame.geometry.is_empty
    dropped_count = int((~usable_rows).sum())
    if dropped_count:
        print(f"  {dropped_count} villages produced an empty boundary and are dropped")
    return result_frame[usable_rows].reset_index(drop=True)


def centre_points_for_boundaries(
    boundary_frame: geopandas.GeoDataFrame,
) -> geopandas.GeoSeries:
    """Return a representative interior point for each boundary.

    `representative_point` is used rather than the centroid, because the centroid of a crescent
    shaped village would fall outside the village itself.
    """
    return boundary_frame.geometry.representative_point()


def absorb_cells_without_census_data(
    boundary_frame: geopandas.GeoDataFrame,
    keep_row: "pandas.Series",
    projected_coordinate_system: int,
    block_column: str = "block_code",
) -> geopandas.GeoDataFrame:
    """Merge the cells of villages with no census row into the nearest village that has one.

    Simply removing those villages would leave holes in the map wherever a block lost all of its
    points, and villages on either side of a hole would no longer touch, which breaks the
    connectivity the study area depends on.

    Absorbing is also closer to the truth than deleting: the points being removed are hamlets and
    other sub-settlements that really do lie inside some revenue village, so giving their ground to
    the nearest village with census data puts it where it belongs. A neighbour in the same block is
    preferred, so that ground stays in its own block wherever that is possible.
    """
    projected_crs = f"EPSG:{projected_coordinate_system}"
    projected_frame = boundary_frame.to_crs(projected_crs).reset_index(drop=True)
    keep_row = keep_row.reset_index(drop=True)

    kept_positions = [position for position, keep in enumerate(keep_row) if keep]
    dropped_positions = [position for position, keep in enumerate(keep_row) if not keep]
    if not kept_positions:
        raise ValueError("No village has census data, so there is nothing to absorb into.")
    if not dropped_positions:
        return boundary_frame

    geometries = list(projected_frame.geometry)
    block_codes = list(projected_frame[block_column])

    whole_area_tree = STRtree([geometries[position] for position in kept_positions])
    positions_by_block: dict[object, list[int]] = {}
    for position in kept_positions:
        positions_by_block.setdefault(block_codes[position], []).append(position)
    trees_by_block = {
        block_code: STRtree([geometries[position] for position in positions])
        for block_code, positions in positions_by_block.items()
    }

    absorbed_by_keeper: dict[int, list] = {position: [] for position in kept_positions}
    for position in dropped_positions:
        own_block_positions = positions_by_block.get(block_codes[position])
        if own_block_positions:
            nearest_in_block = trees_by_block[block_codes[position]].nearest(geometries[position])
            keeper_position = own_block_positions[int(nearest_in_block)]
        else:
            nearest_anywhere = whole_area_tree.nearest(geometries[position])
            keeper_position = kept_positions[int(nearest_anywhere)]
        absorbed_by_keeper[keeper_position].append(geometries[position])

    merged_geometries = []
    for position in kept_positions:
        absorbed = absorbed_by_keeper[position]
        if absorbed:
            merged_geometries.append(
                as_multi_polygon(repair_geometry(unary_union([geometries[position], *absorbed])))
            )
        else:
            merged_geometries.append(as_multi_polygon(geometries[position]))

    absorbed_counts = [len(absorbed_by_keeper[position]) for position in kept_positions]
    print(
        f"  {len(dropped_positions)} settlement areas without census data were absorbed into "
        f"{sum(1 for count in absorbed_counts if count)} neighbouring villages"
    )

    attribute_frame = pandas.DataFrame(
        projected_frame.drop(columns=projected_frame.geometry.name)
    ).iloc[kept_positions].reset_index(drop=True)
    result_frame = geopandas.GeoDataFrame(
        attribute_frame,
        geometry=geopandas.GeoSeries(merged_geometries, crs=projected_crs),
        crs=projected_crs,
    )
    return result_frame.to_crs(boundary_frame.crs)
