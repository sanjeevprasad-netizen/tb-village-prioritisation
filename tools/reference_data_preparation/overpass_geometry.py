"""Turning raw Overpass elements into shapely geometry.

Overpass returns a boundary relation as a list of member ways, each with its own coordinates.
These fragments have to be stitched into rings before they are a polygon, which is what
`build_area_from_relation_members` does.
"""

from __future__ import annotations

from typing import Any, Iterable

from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import linemerge, polygonize, unary_union


def point_from_element(element: dict[str, Any]) -> Point | None:
    """Return the position of a node, or of a way or relation returned with `out center`."""
    if "lat" in element and "lon" in element:
        return Point(float(element["lon"]), float(element["lat"]))
    centre = element.get("center")
    if centre and "lat" in centre and "lon" in centre:
        return Point(float(centre["lon"]), float(centre["lat"]))
    return None


def _line_strings_for_role(element: dict[str, Any], wanted_role: str) -> list[LineString]:
    line_strings: list[LineString] = []
    for member in element.get("members", []):
        if member.get("type") != "way":
            continue
        role = member.get("role") or "outer"
        if role != wanted_role:
            continue
        coordinates = [
            (float(position["lon"]), float(position["lat"]))
            for position in member.get("geometry") or []
            if position is not None
        ]
        if len(coordinates) >= 2:
            line_strings.append(LineString(coordinates))
    return line_strings


def _polygons_from_line_strings(line_strings: Iterable[LineString]) -> list[Polygon]:
    line_strings = list(line_strings)
    if not line_strings:
        return []
    merged_lines = linemerge(line_strings)
    candidate_lines = (
        list(merged_lines.geoms) if merged_lines.geom_type == "MultiLineString" else [merged_lines]
    )
    return [polygon for polygon in polygonize(candidate_lines) if not polygon.is_empty]


def build_area_from_relation_members(element: dict[str, Any]) -> MultiPolygon | None:
    """Assemble a boundary relation fetched with `out geom` into a MultiPolygon.

    Returns None when the member ways do not close into any ring, which happens when a relation
    is incomplete in OpenStreetMap.
    """
    if element.get("type") == "way":
        coordinates = [
            (float(position["lon"]), float(position["lat"]))
            for position in element.get("geometry") or []
        ]
        if len(coordinates) < 4:
            return None
        polygon = Polygon(coordinates)
        return as_multi_polygon(polygon) if polygon.is_valid or polygon.buffer(0).is_valid else None

    outer_polygons = _polygons_from_line_strings(_line_strings_for_role(element, "outer"))
    if not outer_polygons:
        return None
    inner_polygons = _polygons_from_line_strings(_line_strings_for_role(element, "inner"))

    outer_area = unary_union(outer_polygons)
    if inner_polygons:
        outer_area = outer_area.difference(unary_union(inner_polygons))
    return as_multi_polygon(repair_geometry(outer_area))


def repair_geometry(geometry):
    """Return a valid version of a geometry, using the standard zero-width buffer repair."""
    if geometry is None or geometry.is_empty:
        return geometry
    if geometry.is_valid:
        return geometry
    repaired_geometry = geometry.buffer(0)
    return repaired_geometry


def as_multi_polygon(geometry) -> MultiPolygon | None:
    """Return a geometry as a MultiPolygon, dropping any non-polygon parts."""
    if geometry is None or geometry.is_empty:
        return None
    if geometry.geom_type == "Polygon":
        return MultiPolygon([geometry])
    if geometry.geom_type == "MultiPolygon":
        return geometry
    if geometry.geom_type == "GeometryCollection":
        polygon_parts = [part for part in geometry.geoms if part.geom_type in ("Polygon", "MultiPolygon")]
        if not polygon_parts:
            return None
        return as_multi_polygon(unary_union(polygon_parts))
    return None
