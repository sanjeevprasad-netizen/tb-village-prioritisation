"""Fetching village and hamlet locations from OpenStreetMap, and placing each one in a block."""

from __future__ import annotations

import geopandas
import pandas

from .configuration import (
    OFFICIAL_CODE_TAG_NAMES,
    PreparationConfiguration,
    SourceUnavailableError,
    VILLAGE_PLACE_VALUES,
)
from .overpass_client import OverpassClient
from .overpass_geometry import point_from_element


def fetch_village_points(
    client: OverpassClient,
    configuration: PreparationConfiguration,
    district_frame: geopandas.GeoDataFrame,
) -> geopandas.GeoDataFrame:
    """Return every village and hamlet point inside the study districts."""
    place_pattern = "^(" + "|".join(VILLAGE_PLACE_VALUES) + ")$"
    collected_rows: list[dict] = []

    for district_row in district_frame.itertuples():
        minimum_longitude, minimum_latitude, maximum_longitude, maximum_latitude = (
            district_row.geometry.bounds
        )
        bounding_box = (
            f"{minimum_latitude},{minimum_longitude},{maximum_latitude},{maximum_longitude}"
        )
        query_text = f"""
[out:json][timeout:{configuration.overpass_timeout_seconds}];
(
  node({bounding_box})["place"~"{place_pattern}"]["name"];
  way({bounding_box})["place"~"{place_pattern}"]["name"];
);
out center;
"""
        response = client.run_query(
            query_text, f"village and hamlet points in {district_row.district_name}"
        )

        for element in response.get("elements", []):
            tags = element.get("tags", {})
            location_point = point_from_element(element)
            if location_point is None:
                continue
            if not district_row.geometry.contains(location_point):
                continue
            collected_rows.append(
                {
                    "openstreetmap_identifier": element.get("id"),
                    "openstreetmap_element_type": element.get("type"),
                    "village_name": tags.get("name"),
                    "place_value": tags.get("place"),
                    "official_code_from_openstreetmap": _official_code_from_tags(tags),
                    "district_name": district_row.district_name,
                    "geometry": location_point,
                }
            )

    if not collected_rows:
        raise SourceUnavailableError(
            "No village or hamlet points were found inside the study districts. Nothing has "
            "been written."
        )

    village_point_frame = geopandas.GeoDataFrame(
        collected_rows,
        geometry="geometry",
        crs=f"EPSG:{configuration.study_area.geographic_coordinate_system}",
    )
    village_point_frame = _drop_duplicate_points(village_point_frame)
    return village_point_frame.sort_values(
        ["district_name", "village_name", "openstreetmap_identifier"]
    ).reset_index(drop=True)


def _drop_duplicate_points(frame: geopandas.GeoDataFrame) -> geopandas.GeoDataFrame:
    """Remove points that are the same OpenStreetMap feature seen twice.

    A feature can be returned once per district when district bounding boxes overlap.
    """
    return frame.drop_duplicates(
        subset=["openstreetmap_element_type", "openstreetmap_identifier"], keep="first"
    )


def assign_villages_to_blocks(
    village_point_frame: geopandas.GeoDataFrame, block_frame: geopandas.GeoDataFrame
) -> geopandas.GeoDataFrame:
    """Attach block details to every village point, dropping points that fall in no block."""
    block_columns = block_frame[["block_code", "block_name", "district_code", "geometry"]]
    joined_frame = geopandas.sjoin(
        village_point_frame, block_columns, how="left", predicate="within"
    )
    # A point on a shared block edge can match two blocks; keep the first by block code.
    joined_frame = joined_frame.sort_values(
        ["openstreetmap_element_type", "openstreetmap_identifier", "block_code"]
    ).drop_duplicates(subset=["openstreetmap_element_type", "openstreetmap_identifier"], keep="first")

    villages_without_block = joined_frame["block_code"].isna().sum()
    if villages_without_block:
        print(
            f"  {villages_without_block} village points fall outside every block boundary "
            "and are dropped"
        )
    joined_frame = joined_frame[joined_frame["block_code"].notna()].copy()
    if joined_frame.empty:
        raise SourceUnavailableError(
            "Every village point fell outside every block boundary. The two sources do not "
            "line up, so nothing has been written."
        )
    return joined_frame.drop(columns=[column for column in ["index_right"] if column in joined_frame]).reset_index(
        drop=True
    )


def _official_code_from_tags(tags: dict) -> str:
    for tag_name in OFFICIAL_CODE_TAG_NAMES:
        tag_value = tags.get(tag_name)
        if tag_value:
            return str(tag_value).strip()
    return ""
