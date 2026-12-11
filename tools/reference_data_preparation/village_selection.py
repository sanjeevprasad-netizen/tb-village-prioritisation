"""Choosing the study villages: a connected block of about 100 per district across the border.

The scoring and hotspot methods both depend on neighbours, so the selected villages have to form
one connected area rather than scattered pieces. The selection therefore starts from two villages
that touch each other across the district border and grows outwards from each, staying inside its
own district.
"""

from __future__ import annotations

from collections import deque

import geopandas
from shapely.strtree import STRtree


class SelectionError(RuntimeError):
    """The selection could not produce one connected group of villages."""


def build_neighbour_graph(
    boundary_frame: geopandas.GeoDataFrame,
    identifier_column: str,
    touch_tolerance_metres: float,
) -> dict[str, set[str]]:
    """Return, for each village, the set of villages whose boundary meets its own.

    Two villages are neighbours when their polygons come within the tolerance of each other.
    Polygons that share an edge can miss a strict `touches` test by a fraction of a millimetre
    after reprojection, so a small tolerance is used instead.
    """
    identifiers = list(boundary_frame[identifier_column])
    geometries = list(boundary_frame.geometry)
    spatial_index = STRtree(geometries)

    neighbours: dict[str, set[str]] = {identifier: set() for identifier in identifiers}
    for position, geometry in enumerate(geometries):
        search_area = geometry.buffer(touch_tolerance_metres)
        for candidate_position in spatial_index.query(search_area):
            candidate_position = int(candidate_position)
            if candidate_position == position:
                continue
            candidate_geometry = geometries[candidate_position]
            if search_area.intersects(candidate_geometry):
                neighbours[identifiers[position]].add(identifiers[candidate_position])
                neighbours[identifiers[candidate_position]].add(identifiers[position])
    return neighbours


def choose_border_seed_pair(
    boundary_frame: geopandas.GeoDataFrame,
    neighbours: dict[str, set[str]],
    identifier_column: str,
    district_column: str,
    first_district_name: str,
    second_district_name: str,
) -> tuple[str, str]:
    """Return one village in each district that touch each other across the border.

    When several pairs qualify, the pair that shares the longest boundary is chosen, because a
    long shared edge is a real border rather than a single touching corner. Ties are broken by
    identifier so that the result is the same on every run.
    """
    district_of = dict(zip(boundary_frame[identifier_column], boundary_frame[district_column]))
    geometry_of = dict(zip(boundary_frame[identifier_column], boundary_frame.geometry))

    candidate_pairs: list[tuple[float, str, str]] = []
    for first_identifier, neighbour_identifiers in neighbours.items():
        if district_of.get(first_identifier) != first_district_name:
            continue
        for second_identifier in neighbour_identifiers:
            if district_of.get(second_identifier) != second_district_name:
                continue
            shared_length = (
                geometry_of[first_identifier]
                .boundary.intersection(geometry_of[second_identifier].boundary)
                .length
            )
            candidate_pairs.append((shared_length, first_identifier, second_identifier))

    if not candidate_pairs:
        raise SelectionError(
            f"No village in {first_district_name} touches a village in {second_district_name}, "
            "so no connected study area crossing the border can be built. Nothing has been "
            "written. This usually means the two district boundaries do not meet in the source "
            "data, or that village boundaries were clipped in a way that leaves a gap."
        )

    candidate_pairs.sort(key=lambda pair: (-pair[0], pair[1], pair[2]))
    _, first_seed, second_seed = candidate_pairs[0]
    return first_seed, second_seed


def grow_from_seed(
    seed_identifier: str,
    neighbours: dict[str, set[str]],
    district_of: dict[str, str],
    district_name: str,
    wanted_count: int,
) -> list[str]:
    """Collect villages breadth-first from a seed, staying inside one district.

    The frontier is kept in identifier order so that the same seed always gives the same group.
    """
    collected: list[str] = []
    visited: set[str] = {seed_identifier}
    queue: deque[str] = deque([seed_identifier])

    while queue and len(collected) < wanted_count:
        current_identifier = queue.popleft()
        if district_of.get(current_identifier) != district_name:
            continue
        collected.append(current_identifier)
        for neighbour_identifier in sorted(neighbours.get(current_identifier, set())):
            if neighbour_identifier in visited:
                continue
            if district_of.get(neighbour_identifier) != district_name:
                continue
            visited.add(neighbour_identifier)
            queue.append(neighbour_identifier)

    return collected


def count_connected_components(
    identifiers: list[str], neighbours: dict[str, set[str]]
) -> int:
    """Return how many separate pieces the given villages form among themselves."""
    remaining = set(identifiers)
    component_count = 0
    while remaining:
        component_count += 1
        start_identifier = min(remaining)
        queue = deque([start_identifier])
        remaining.discard(start_identifier)
        while queue:
            current_identifier = queue.popleft()
            for neighbour_identifier in neighbours.get(current_identifier, set()):
                if neighbour_identifier in remaining:
                    remaining.discard(neighbour_identifier)
                    queue.append(neighbour_identifier)
    return component_count


def select_connected_villages(
    boundary_frame: geopandas.GeoDataFrame,
    identifier_column: str,
    district_column: str,
    district_names: tuple[str, str],
    villages_per_district: int,
    touch_tolerance_metres: float,
) -> tuple[list[str], dict[str, set[str]]]:
    """Return the selected village identifiers and the neighbour graph they came from.

    Fails loudly when a district cannot supply enough villages, or when the selected villages do
    not form one connected area.
    """
    neighbours = build_neighbour_graph(boundary_frame, identifier_column, touch_tolerance_metres)
    district_of = dict(zip(boundary_frame[identifier_column], boundary_frame[district_column]))

    first_district_name, second_district_name = district_names
    first_seed, second_seed = choose_border_seed_pair(
        boundary_frame,
        neighbours,
        identifier_column,
        district_column,
        first_district_name,
        second_district_name,
    )

    first_group = grow_from_seed(
        first_seed, neighbours, district_of, first_district_name, villages_per_district
    )
    second_group = grow_from_seed(
        second_seed, neighbours, district_of, second_district_name, villages_per_district
    )

    for district_name, group in (
        (first_district_name, first_group),
        (second_district_name, second_group),
    ):
        if len(group) < villages_per_district:
            raise SelectionError(
                f"Only {len(group)} villages could be reached in {district_name} by growing from "
                f"its seed, but {villages_per_district} were wanted. Nothing has been written. "
                "The village boundaries in that district are probably not all connected; check "
                "the boundary source, or lower --villages-per-district."
            )

    selected_identifiers = sorted(set(first_group) | set(second_group))
    component_count = count_connected_components(selected_identifiers, neighbours)
    if component_count != 1:
        raise SelectionError(
            f"The selected villages form {component_count} separate groups rather than one "
            "connected area. Nothing has been written."
        )

    return selected_identifiers, neighbours
