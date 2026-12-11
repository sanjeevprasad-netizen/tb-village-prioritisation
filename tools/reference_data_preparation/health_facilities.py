"""Fetching health facilities from OpenStreetMap health tags."""

from __future__ import annotations

import geopandas

from .configuration import (
    HEALTH_FACILITY_TAG_FILTERS,
    PreparationConfiguration,
    SourceUnavailableError,
)
from .overpass_client import OverpassClient
from .overpass_geometry import point_from_element


def fetch_health_facilities(
    client: OverpassClient,
    configuration: PreparationConfiguration,
    district_frame: geopandas.GeoDataFrame,
) -> geopandas.GeoDataFrame:
    """Return hospitals, clinics and health centres inside the study districts.

    Facilities just outside a district still matter, because the nearest facility to a village on
    the edge of the study area may sit beyond the border. The search therefore uses the bounding
    box of the whole study area rather than the district outlines.
    """
    study_bounds = district_frame.total_bounds
    minimum_longitude, minimum_latitude, maximum_longitude, maximum_latitude = study_bounds
    bounding_box = f"{minimum_latitude},{minimum_longitude},{maximum_latitude},{maximum_longitude}"

    tag_filter_lines = "\n".join(
        f"  node({bounding_box}){tag_filter};\n"
        f"  way({bounding_box}){tag_filter};\n"
        f"  relation({bounding_box}){tag_filter};"
        for tag_filter in HEALTH_FACILITY_TAG_FILTERS
    )
    query_text = f"""
[out:json][timeout:{configuration.overpass_timeout_seconds}];
(
{tag_filter_lines}
);
out center;
"""
    response = client.run_query(query_text, "health facilities")

    collected_rows: list[dict] = []
    seen_features: set[tuple[str, int]] = set()
    for element in response.get("elements", []):
        feature_key = (element.get("type", ""), element.get("id", 0))
        if feature_key in seen_features:
            continue
        location_point = point_from_element(element)
        if location_point is None:
            continue
        tags = element.get("tags", {})
        seen_features.add(feature_key)
        collected_rows.append(
            {
                "openstreetmap_identifier": element.get("id"),
                "facility_name": tags.get("name") or "Unnamed facility",
                "facility_type": tags.get("amenity") or tags.get("healthcare") or "unknown",
                "geometry": location_point,
            }
        )

    if not collected_rows:
        raise SourceUnavailableError(
            "No health facilities were found in the study area. Facility distance is one of the "
            "six scoring indicators, so the tool stops rather than writing an empty file."
        )

    facility_frame = geopandas.GeoDataFrame(
        collected_rows,
        geometry="geometry",
        crs=f"EPSG:{configuration.study_area.geographic_coordinate_system}",
    )
    return facility_frame.sort_values("openstreetmap_identifier").reset_index(drop=True)
