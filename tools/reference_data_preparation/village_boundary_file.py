"""Reading real village boundary polygons from a file, which the specification prefers.

Option (a) in the specification is real village boundary polygons from an open dataset. One such
dataset is the village boundary shapefile for Jharkhand, 2011, which is published with the
Primary Census Abstract linked to it. The licence of any such dataset has to be read and recorded
before use, so the file is supplied by the person running the tool rather than downloaded here.

Any format geopandas can read works: shapefile, GeoPackage, GeoJSON.
"""

from __future__ import annotations

from pathlib import Path

import geopandas

from .configuration import SourceUnavailableError
from .name_normalisation import normalise_name

# Published village boundary datasets spell these columns in many ways, so the lists below are
# deliberately generous. The first spelling that matches a column in the file is the one used.
_NAME_COLUMN_SPELLINGS = (
    "VILLAGE NAME", "VILLNAME", "VILLNAME11", "VILL NAME", "V NAME", "NAME11", "NAME 11",
    "NAME 2011", "AREA NAME", "VILLAGE", "NAME1", "NAME",
)
_CODE_COLUMN_SPELLINGS = (
    "C CODE11", "C CODE 11", "C CODE01", "CCODE11", "VILLCODE11", "VILLAGE CODE 2011",
    "VILLAGE CODE", "VILLCODE", "VILL CODE", "CENSUS CODE", "CENSUSCODE", "CEN CODE",
    "CEN 2011", "CODE 2011", "TV CODE", "V CODE", "VCODE",
)
_BLOCK_COLUMN_SPELLINGS = (
    "SUBDISTRICT NAME", "SUB DISTRICT", "SUBDIST NAME", "SUBDIST11", "TEHSIL NAME", "TEHSIL",
    "TAHSIL", "BLOCK NAME", "BLOCK", "SUB DIST", "TEHSIL11",
)
_DISTRICT_COLUMN_SPELLINGS = (
    "DISTRICT NAME", "DISTNAME", "DIST NAME", "DISTRICT11", "DIST11", "DISTRICT",
)


def read_village_boundary_file(
    file_path: Path, district_names: tuple[str, ...], geographic_coordinate_system: int
) -> geopandas.GeoDataFrame:
    """Return village polygons for the wanted districts, in EPSG:4326.

    The returned frame has columns: village_name, official_code_from_boundary_file,
    block_name_from_boundary_file, district_name (when the file names districts), geometry.
    """
    if not file_path.exists():
        raise SourceUnavailableError(f"The village boundary file {file_path} does not exist.")

    try:
        boundary_frame = geopandas.read_file(file_path)
    except Exception as error:  # noqa: BLE001 - the cause is reported to the person running it
        raise SourceUnavailableError(
            f"The village boundary file {file_path} could not be read: {error}"
        ) from error

    if boundary_frame.empty:
        raise SourceUnavailableError(f"The village boundary file {file_path} holds no features.")

    if boundary_frame.crs is None:
        raise SourceUnavailableError(
            f"The village boundary file {file_path} does not say which coordinate system it "
            "uses, so its polygons cannot be placed on the map. Nothing has been written."
        )
    boundary_frame = boundary_frame.to_crs(f"EPSG:{geographic_coordinate_system}")

    column_for = {
        "village_name": _find_column(boundary_frame.columns, _NAME_COLUMN_SPELLINGS),
        "official_code": _find_column(boundary_frame.columns, _CODE_COLUMN_SPELLINGS),
        "block_name": _find_column(boundary_frame.columns, _BLOCK_COLUMN_SPELLINGS),
        "district_name": _find_column(boundary_frame.columns, _DISTRICT_COLUMN_SPELLINGS),
    }
    if column_for["village_name"] is None:
        raise SourceUnavailableError(
            f"No column in {file_path.name} was recognised as the village name. Its columns are: "
            f"{list(boundary_frame.columns)}. Add the spelling to _NAME_COLUMN_SPELLINGS in "
            "village_boundary_file.py."
        )

    if column_for["district_name"] is not None:
        wanted_normalised = {normalise_name(name) for name in district_names}
        matching_rows = boundary_frame[column_for["district_name"]].map(normalise_name).isin(
            wanted_normalised
        )
        boundary_frame = boundary_frame[matching_rows]
        if boundary_frame.empty:
            raise SourceUnavailableError(
                f"The village boundary file {file_path.name} holds no villages for "
                f"{', '.join(district_names)}."
            )

    result_frame = geopandas.GeoDataFrame(
        {
            "village_name": boundary_frame[column_for["village_name"]].astype(str).str.strip(),
            "official_code_from_boundary_file": (
                boundary_frame[column_for["official_code"]].astype(str).str.strip()
                if column_for["official_code"]
                else ""
            ),
            "block_name_from_boundary_file": (
                boundary_frame[column_for["block_name"]].astype(str).str.strip()
                if column_for["block_name"]
                else ""
            ),
            "district_name_from_boundary_file": (
                boundary_frame[column_for["district_name"]].astype(str).str.strip()
                if column_for["district_name"]
                else ""
            ),
            "geometry": boundary_frame.geometry.values,
        },
        geometry="geometry",
        crs=f"EPSG:{geographic_coordinate_system}",
    )
    return result_frame.reset_index(drop=True)


def _find_column(columns, spellings: tuple[str, ...]) -> str | None:
    normalised_to_original = {normalise_name(column): column for column in columns}
    for spelling in spellings:
        original_column = normalised_to_original.get(normalise_name(spelling))
        if original_column is not None:
            return original_column
    return None
