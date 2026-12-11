"""Fetching district and block boundaries for the study area from OpenStreetMap.

India's administrative levels in OpenStreetMap are not applied consistently, so the tool asks for
a range of levels and then decides what is what: a district is the relation whose name matches one
of the wanted districts, and a block is a relation that lies inside a chosen district and is
clearly smaller than it.
"""

from __future__ import annotations

import geopandas
from shapely.geometry import MultiPolygon

from .configuration import (
    BLOCK_ADMINISTRATIVE_LEVELS,
    DISTRICT_ADMINISTRATIVE_LEVELS,
    PreparationConfiguration,
    SourceUnavailableError,
)
from .name_normalisation import normalise_name
from .overpass_client import OverpassClient
from .overpass_geometry import build_area_from_relation_members

# A block must be smaller than this share of its district's area, which keeps a duplicate of the
# district outline from being treated as a block.
MAXIMUM_BLOCK_SHARE_OF_DISTRICT_AREA = 0.9
# A block must overlap its district by at least this share of the block's own area.
MINIMUM_BLOCK_OVERLAP_SHARE = 0.5


def _administrative_level_pattern(levels: tuple[int, ...]) -> str:
    return "^(" + "|".join(str(level) for level in levels) + ")$"


def fetch_district_boundaries(
    client: OverpassClient, configuration: PreparationConfiguration
) -> geopandas.GeoDataFrame:
    """Return one row per wanted district, with its boundary as a MultiPolygon in EPSG:4326."""
    study_area = configuration.study_area
    name_pattern = "^(" + "|".join(study_area.district_names) + ")$"
    query_text = f"""
[out:json][timeout:{configuration.overpass_timeout_seconds}];
area["ISO3166-2"="{study_area.state_iso_code}"]["admin_level"="4"]->.state_area;
relation(area.state_area)
  ["boundary"="administrative"]
  ["admin_level"~"{_administrative_level_pattern(DISTRICT_ADMINISTRATIVE_LEVELS)}"]
  ["name"~"{name_pattern}",i];
out geom;
"""
    response = client.run_query(query_text, "district boundaries")

    collected_rows: dict[str, dict] = {}
    for element in response.get("elements", []):
        tags = element.get("tags", {})
        element_name = tags.get("name", "")
        matching_district = next(
            (
                wanted_name
                for wanted_name in study_area.district_names
                if normalise_name(wanted_name) == normalise_name(element_name)
            ),
            None,
        )
        if matching_district is None:
            continue
        boundary_polygon = build_area_from_relation_members(element)
        if boundary_polygon is None:
            continue
        candidate_row = {
            "district_code": _official_code_from_tags(tags, element),
            "district_name": matching_district,
            "state_name": study_area.state_name,
            "openstreetmap_identifier": element.get("id"),
            "administrative_level": tags.get("admin_level"),
            "geometry": boundary_polygon,
        }
        # When more than one relation matches a name, keep the largest, which is the district
        # rather than a town of the same name.
        existing_row = collected_rows.get(matching_district)
        if existing_row is None or candidate_row["geometry"].area > existing_row["geometry"].area:
            collected_rows[matching_district] = candidate_row

    missing_districts = [
        name for name in study_area.district_names if name not in collected_rows
    ]
    if missing_districts:
        raise SourceUnavailableError(
            "No usable boundary was found in OpenStreetMap for these districts: "
            f"{', '.join(missing_districts)}. Nothing has been written. Check the district "
            "names in the configuration, or widen DISTRICT_ADMINISTRATIVE_LEVELS."
        )

    district_frame = geopandas.GeoDataFrame(
        list(collected_rows.values()), geometry="geometry", crs=f"EPSG:{study_area.geographic_coordinate_system}"
    )
    return district_frame.sort_values("district_name").reset_index(drop=True)


def fetch_block_boundaries(
    client: OverpassClient,
    configuration: PreparationConfiguration,
    district_frame: geopandas.GeoDataFrame,
) -> geopandas.GeoDataFrame:
    """Return the blocks inside each district, as MultiPolygons in EPSG:4326."""
    study_area = configuration.study_area
    collected_block_rows: list[dict] = []

    for district_row in district_frame.itertuples():
        district_polygon = district_row.geometry
        minimum_longitude, minimum_latitude, maximum_longitude, maximum_latitude = district_polygon.bounds
        bounding_box = (
            f"{minimum_latitude},{minimum_longitude},{maximum_latitude},{maximum_longitude}"
        )
        query_text = f"""
[out:json][timeout:{configuration.overpass_timeout_seconds}];
relation({bounding_box})
  ["boundary"="administrative"]
  ["admin_level"~"{_administrative_level_pattern(BLOCK_ADMINISTRATIVE_LEVELS)}"];
out geom;
"""
        response = client.run_query(
            query_text, f"block boundaries in {district_row.district_name}"
        )

        for element in response.get("elements", []):
            tags = element.get("tags", {})
            block_polygon = build_area_from_relation_members(element)
            if block_polygon is None or block_polygon.is_empty:
                continue
            if block_polygon.area > district_polygon.area * MAXIMUM_BLOCK_SHARE_OF_DISTRICT_AREA:
                continue
            overlap_area = block_polygon.intersection(district_polygon).area
            if overlap_area < block_polygon.area * MINIMUM_BLOCK_OVERLAP_SHARE:
                continue
            collected_block_rows.append(
                {
                    "block_code": _official_code_from_tags(tags, element),
                    "block_name": tags.get("name") or f"Block {element.get('id')}",
                    "district_name": district_row.district_name,
                    "openstreetmap_identifier": element.get("id"),
                    "administrative_level": tags.get("admin_level"),
                    "geometry": block_polygon,
                }
            )

    if not collected_block_rows:
        raise SourceUnavailableError(
            "No block boundaries were found inside the chosen districts. Nothing has been "
            "written. Widen BLOCK_ADMINISTRATIVE_LEVELS, or supply block boundaries as a file."
        )

    block_frame = geopandas.GeoDataFrame(
        collected_block_rows,
        geometry="geometry",
        crs=f"EPSG:{study_area.geographic_coordinate_system}",
    )
    block_frame = _keep_smallest_level_per_district(block_frame)
    return block_frame.sort_values(["district_name", "block_name"]).reset_index(drop=True)


def _keep_smallest_level_per_district(block_frame: geopandas.GeoDataFrame) -> geopandas.GeoDataFrame:
    """Keep one administrative level per district: the one that divides it into the most pieces.

    Several levels can be present in the same area (a subdistrict and a block covering the same
    ground, for example). Mixing them would make villages belong to two overlapping blocks, so the
    level that gives the finest division of each district is the one kept.
    """
    kept_frames = []
    for district_name, district_blocks in block_frame.groupby("district_name"):
        level_counts = district_blocks.groupby("administrative_level").size()
        best_level = level_counts.sort_values(ascending=False).index[0]
        kept_frames.append(district_blocks[district_blocks["administrative_level"] == best_level])
    import pandas

    return geopandas.GeoDataFrame(
        pandas.concat(kept_frames, ignore_index=True), geometry="geometry", crs=block_frame.crs
    )


def _official_code_from_tags(tags: dict, element: dict) -> str:
    """Return an official code from the tags when there is one, else a code based on the OSM id."""
    from .configuration import OFFICIAL_CODE_TAG_NAMES

    for tag_name in OFFICIAL_CODE_TAG_NAMES:
        tag_value = tags.get(tag_name)
        if tag_value:
            return str(tag_value).strip()
    return f"OSM{element.get('id')}"


def assign_blocks_to_districts(
    block_frame: geopandas.GeoDataFrame, district_frame: geopandas.GeoDataFrame
) -> geopandas.GeoDataFrame:
    """Attach the district code to every block, by the district the block was found in."""
    district_codes = dict(zip(district_frame["district_name"], district_frame["district_code"]))
    block_frame = block_frame.copy()
    block_frame["district_code"] = block_frame["district_name"].map(district_codes)
    return block_frame
