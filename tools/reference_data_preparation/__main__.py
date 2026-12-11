"""One-time preparation of real reference data for the study area.

Run it from the repository root:

    python -m tools.reference_data_preparation --census-population-file <path>

It writes village_master.csv, village_boundaries.geojson, block_boundaries.geojson,
district_boundaries.geojson and health_facilities.csv into data/source_drops/, and records every
source and its licence in docs/reference_data_sources.md.

If a source cannot be reached or does not line up with the others, the tool stops and reports
rather than writing partial or invented data.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import geopandas
import pandas

from .administrative_boundaries import (
    assign_blocks_to_districts,
    fetch_block_boundaries,
    fetch_district_boundaries,
)
from .census_population import read_census_population_files
from .configuration import PreparationConfiguration, SourceUnavailableError, StudyAreaConfiguration
from .health_facilities import fetch_health_facilities
from .matching import match_census_population_to_villages
from .name_normalisation import normalise_name
from .overpass_client import OverpassClient
from .village_boundary_file import read_village_boundary_file
from .village_points import assign_villages_to_blocks, fetch_village_points
from .village_selection import SelectionError, select_connected_villages
from .voronoi_boundaries import (
    absorb_cells_without_census_data,
    build_voronoi_village_boundaries,
)
from .writers import (
    write_geojson,
    write_health_facilities,
    write_source_record,
    write_village_master,
)


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.reference_data_preparation",
        description="Prepare real village, boundary and health facility data for the study area.",
    )
    parser.add_argument(
        "--census-population-file",
        type=Path,
        required=True,
        nargs="+",
        help=(
            "Census of India 2011 Primary Census Abstract at village level (.xlsx or .csv). "
            "The abstract is published one district at a time, so more than one file can be "
            "given, separated by spaces. Download from censusindia.gov.in and record the licence."
        ),
    )
    parser.add_argument(
        "--village-boundary-file",
        type=Path,
        default=None,
        help=(
            "Optional real village boundary polygons (shapefile, GeoPackage or GeoJSON). When "
            "given, these are used and boundary_source is 'official'. Without it, boundaries are "
            "built as Voronoi cells from OpenStreetMap village points and marked 'voronoi'."
        ),
    )
    parser.add_argument(
        "--project-root", type=Path, default=Path("."), help="Repository root (default: .)"
    )
    parser.add_argument(
        "--villages-per-district", type=int, default=100, help="Villages to collect per district"
    )
    parser.add_argument(
        "--overpass-endpoint-url",
        default=PreparationConfiguration().overpass_endpoint_url,
        help="Overpass API endpoint to query",
    )
    parser.add_argument(
        "--drop-unmatched-villages",
        action="store_true",
        help=(
            "Keep only villages that matched a census row, so every population is real. "
            "OpenStreetMap holds many hamlet and sub-settlement points that are not separate "
            "Census 2011 revenue villages; without this flag they are kept with a population "
            "estimated from their block median and population_is_estimated set to true."
        ),
    )
    parser.add_argument(
        "--refresh-cache",
        action="store_true",
        help="Ignore cached Overpass responses and fetch everything again",
    )
    return parser


def main(argument_list: list[str] | None = None) -> int:
    arguments = build_argument_parser().parse_args(argument_list)
    configuration = PreparationConfiguration(
        study_area=StudyAreaConfiguration(),
        overpass_endpoint_url=arguments.overpass_endpoint_url,
        villages_per_district=arguments.villages_per_district,
        project_root=arguments.project_root,
    )

    try:
        return _prepare_reference_data(configuration, arguments)
    except (SourceUnavailableError, SelectionError, ValueError) as error:
        print("\nSTOPPED. No files have been written.\n", file=sys.stderr)
        print(str(error), file=sys.stderr)
        return 1


def _prepare_reference_data(
    configuration: PreparationConfiguration, arguments: argparse.Namespace
) -> int:
    study_area = configuration.study_area
    projected_crs = f"EPSG:{study_area.projected_coordinate_system}"
    client = OverpassClient(configuration, refresh_cache=arguments.refresh_cache)

    print("Step 1: district boundaries")
    district_frame = fetch_district_boundaries(client, configuration)
    print(f"  {len(district_frame)} districts: {', '.join(district_frame['district_name'])}")

    print("Step 2: block boundaries")
    block_frame = fetch_block_boundaries(client, configuration, district_frame)
    block_frame = assign_blocks_to_districts(block_frame, district_frame)
    print(f"  {len(block_frame)} blocks")

    print("Step 3: census population")
    census_frame = read_census_population_files(
        list(arguments.census_population_file), study_area.district_names
    )
    print(f"  {len(census_frame)} census village rows for the study districts")
    district_frame, block_frame = _apply_census_codes(district_frame, block_frame, census_frame)

    print("Step 4: village geometry")
    if arguments.village_boundary_file is not None:
        village_frame = _villages_from_boundary_file(
            arguments.village_boundary_file, configuration, block_frame
        )
    else:
        village_frame = _villages_from_openstreetmap_points(client, configuration, block_frame)
    print(f"  {len(village_frame)} villages with a boundary ({village_frame['boundary_source'].iloc[0]})")

    print("Step 5: matching census population to villages")
    village_frame = match_census_population_to_villages(village_frame, census_frame)
    match_counts = village_frame["match_method"].value_counts().to_dict()
    print(f"  match methods: {match_counts}")
    estimated_count = int(village_frame["population_is_estimated"].sum())
    print(f"  {estimated_count} villages have an estimated population")
    if estimated_count == len(village_frame):
        raise SourceUnavailableError(
            "No village could be matched to the census file, so every population would be a "
            "guess. Nothing has been written. Check that the census file covers "
            f"{', '.join(study_area.district_names)} at village level."
        )

    if arguments.drop_unmatched_villages:
        has_census_row = village_frame["match_method"] != "UNMATCHED"
        kept_count = int(has_census_row.sum())
        print(f"  keeping the {kept_count} villages with a census row")
        if kept_count < configuration.villages_per_district * 2:
            raise SourceUnavailableError(
                f"Only {kept_count} villages matched a census row, which is fewer than the "
                f"{configuration.villages_per_district * 2} the selection needs. Nothing has "
                "been written. Run without --drop-unmatched-villages, or lower "
                "--villages-per-district."
            )
        if str(village_frame["boundary_source"].iloc[0]) == "voronoi":
            village_frame = absorb_cells_without_census_data(
                village_frame, has_census_row, study_area.projected_coordinate_system
            )
        else:
            village_frame = village_frame[has_census_row].reset_index(drop=True)

    village_frame = _assign_village_codes(village_frame)

    print("Step 6: selecting a connected study area")
    projected_villages = village_frame.to_crs(projected_crs)
    selected_identifiers, neighbours = select_connected_villages(
        projected_villages,
        identifier_column="village_code",
        district_column="district_name",
        district_names=(study_area.district_names[0], study_area.district_names[1]),
        villages_per_district=configuration.villages_per_district,
        touch_tolerance_metres=configuration.neighbour_touch_tolerance_metres,
    )
    village_frame = village_frame[village_frame["village_code"].isin(selected_identifiers)].copy()
    print(f"  {len(village_frame)} villages selected, forming one connected area")
    per_district_counts = village_frame["district_name"].value_counts().to_dict()
    print(f"  per district: {per_district_counts}")

    block_frame = block_frame[block_frame["block_code"].isin(set(village_frame["block_code"]))].copy()
    print(f"  {len(block_frame)} blocks hold the selected villages")

    print("Step 7: health facilities")
    facility_frame = fetch_health_facilities(client, configuration, district_frame)
    print(f"  {len(facility_frame)} facilities")

    print("Step 8: writing files")
    written_paths = _write_all_outputs(
        configuration, village_frame, block_frame, district_frame, facility_frame
    )
    for written_path in written_paths:
        print(f"  wrote {written_path}")

    _write_sources_record(
        configuration, arguments, village_frame, block_frame, district_frame, facility_frame
    )
    print(f"  wrote {configuration.source_record_path}")
    print("\nDone. Phase 1 outputs are in data/source_drops/.")
    return 0


def _apply_census_codes(
    district_frame: geopandas.GeoDataFrame,
    block_frame: geopandas.GeoDataFrame,
    census_frame: pandas.DataFrame,
) -> tuple[geopandas.GeoDataFrame, geopandas.GeoDataFrame]:
    """Replace OpenStreetMap based codes with official census codes where the names match."""
    district_frame = district_frame.copy()
    block_frame = block_frame.copy()

    if "district_code" in census_frame.columns and "district_name" in census_frame.columns:
        census_district_codes = {
            normalise_name(row["district_name"]): row["district_code"]
            for row in census_frame.to_dict("records")
            if row.get("district_code")
        }
        district_frame["district_code"] = [
            census_district_codes.get(normalise_name(name), code)
            for name, code in zip(district_frame["district_name"], district_frame["district_code"])
        ]
        block_frame["district_code"] = [
            census_district_codes.get(normalise_name(name), code)
            for name, code in zip(block_frame["district_name"], block_frame["district_code"])
        ]

    if "subdistrict_code" in census_frame.columns and "subdistrict_name" in census_frame.columns:
        # Keyed by district as well as block name: two districts can each hold a block of the
        # same name, and keying by name alone would give both of them the same code.
        has_census_district_names = "district_name" in census_frame.columns
        census_block_codes = {
            (
                normalise_name(row["district_name"]) if has_census_district_names else "",
                normalise_name(row["subdistrict_name"]),
            ): row["subdistrict_code"]
            for row in census_frame.to_dict("records")
            if row.get("subdistrict_code")
        }
        block_frame["block_code"] = [
            census_block_codes.get(
                (normalise_name(district_name) if has_census_district_names else "",
                 normalise_name(block_name)),
                code,
            )
            for district_name, block_name, code in zip(
                block_frame["district_name"], block_frame["block_name"], block_frame["block_code"]
            )
        ]

    if block_frame["block_code"].duplicated().any():
        duplicated_codes = block_frame.loc[block_frame["block_code"].duplicated(), "block_code"]
        raise SourceUnavailableError(
            "Two blocks ended up with the same code after applying census codes: "
            f"{sorted(set(duplicated_codes))}. Nothing has been written."
        )
    return district_frame, block_frame


def _villages_from_boundary_file(
    boundary_file_path: Path,
    configuration: PreparationConfiguration,
    block_frame: geopandas.GeoDataFrame,
) -> geopandas.GeoDataFrame:
    study_area = configuration.study_area
    boundary_frame = read_village_boundary_file(
        boundary_file_path, study_area.district_names, study_area.geographic_coordinate_system
    )
    boundary_frame["centre_point_geographic"] = boundary_frame.geometry.representative_point()

    point_frame = boundary_frame.set_geometry("centre_point_geographic")
    joined_frame = geopandas.sjoin(
        point_frame,
        block_frame[["block_code", "block_name", "district_name", "geometry"]],
        how="left",
        predicate="within",
    )
    joined_frame = joined_frame[joined_frame["block_code"].notna()].copy()
    if joined_frame.empty:
        raise SourceUnavailableError(
            "No village from the boundary file falls inside any block boundary. The two sources "
            "do not line up, so nothing has been written."
        )

    village_frame = geopandas.GeoDataFrame(
        {
            "village_name": joined_frame["village_name"],
            "official_code_from_openstreetmap": joined_frame["official_code_from_boundary_file"],
            "block_code": joined_frame["block_code"],
            "block_name": joined_frame["block_name"],
            "district_name": joined_frame["district_name"],
            "boundary_source": "official",
            "centre_point_geographic": joined_frame["centre_point_geographic"],
            "geometry": boundary_frame.loc[joined_frame.index, "geometry"].values,
        },
        geometry="geometry",
        crs=f"EPSG:{study_area.geographic_coordinate_system}",
    )
    return village_frame.reset_index(drop=True)


def _villages_from_openstreetmap_points(
    client: OverpassClient,
    configuration: PreparationConfiguration,
    block_frame: geopandas.GeoDataFrame,
) -> geopandas.GeoDataFrame:
    study_area = configuration.study_area
    district_frame_for_points = block_frame.dissolve(by="district_name").reset_index()[
        ["district_name", "geometry"]
    ]
    point_frame = fetch_village_points(client, configuration, district_frame_for_points)
    point_frame = assign_villages_to_blocks(point_frame, block_frame)
    print(f"  {len(point_frame)} village points inside a block")

    boundary_frame = build_voronoi_village_boundaries(
        point_frame, block_frame, study_area.projected_coordinate_system
    )
    geographic_frame = boundary_frame.to_crs(f"EPSG:{study_area.geographic_coordinate_system}")
    geographic_frame["centre_point_geographic"] = (
        geopandas.GeoSeries(boundary_frame["centre_point"], crs=boundary_frame.crs)
        .to_crs(f"EPSG:{study_area.geographic_coordinate_system}")
        .values
    )
    columns_to_keep = [
        "village_name",
        "official_code_from_openstreetmap",
        "block_code",
        "block_name",
        "district_name",
        "boundary_source",
        "centre_point_geographic",
        "geometry",
    ]
    return geographic_frame[columns_to_keep].reset_index(drop=True)


def _assign_village_codes(village_frame: geopandas.GeoDataFrame) -> geopandas.GeoDataFrame:
    """Give every village a stable code: the census code when matched, else a recorded fallback."""
    village_frame = village_frame.copy().reset_index(drop=True)

    village_codes: list[str] = []
    used_codes: set[str] = set()
    for position, row in enumerate(village_frame.to_dict("records")):
        candidate_code = str(row.get("census_village_code") or "").strip()
        if not candidate_code:
            candidate_code = str(row.get("official_code_from_openstreetmap") or "").strip()
        if not candidate_code:
            candidate_code = f"UNMATCHED{position:05d}"
        if candidate_code in used_codes:
            candidate_code = f"{candidate_code}_{position:05d}"
        used_codes.add(candidate_code)
        village_codes.append(candidate_code)

    village_frame["village_code"] = village_codes
    suffixed_codes = [code for code in village_codes if "_" in code]
    if suffixed_codes:
        raise SourceUnavailableError(
            f"{len(suffixed_codes)} villages ended up sharing a census code, for example "
            f"{suffixed_codes[0]}. Each census village must belong to one village only. "
            "Nothing has been written."
        )
    if village_frame["village_code"].duplicated().any():
        raise SourceUnavailableError("Village codes are not unique. Nothing has been written.")
    return village_frame


def _write_all_outputs(
    configuration: PreparationConfiguration,
    village_frame: geopandas.GeoDataFrame,
    block_frame: geopandas.GeoDataFrame,
    district_frame: geopandas.GeoDataFrame,
    facility_frame: geopandas.GeoDataFrame,
) -> list[Path]:
    study_area = configuration.study_area
    block_district_codes = dict(zip(block_frame["block_code"], block_frame["district_code"]))

    master_frame = pandas.DataFrame(
        {
            "village_code": village_frame["village_code"],
            "village_name": village_frame["village_name"],
            "block_code": village_frame["block_code"],
            "block_name": village_frame["block_name"],
            "district_code": village_frame["block_code"].map(block_district_codes),
            "district_name": village_frame["district_name"],
            "state_name": study_area.state_name,
            "population": village_frame["population"],
            "household_count": village_frame["household_count"],
            "scheduled_tribe_population_percentage": village_frame[
                "scheduled_tribe_population_percentage"
            ],
            "scheduled_caste_population_percentage": village_frame[
                "scheduled_caste_population_percentage"
            ],
            "population_is_estimated": village_frame["population_is_estimated"],
            "latitude": [point.y for point in village_frame["centre_point_geographic"]],
            "longitude": [point.x for point in village_frame["centre_point_geographic"]],
            "boundary_source": village_frame["boundary_source"],
        }
    )

    facility_output_frame = pandas.DataFrame(
        {
            "facility_name": facility_frame["facility_name"],
            "facility_type": facility_frame["facility_type"],
            "openstreetmap_identifier": facility_frame["openstreetmap_identifier"],
            "latitude": facility_frame.geometry.y,
            "longitude": facility_frame.geometry.x,
        }
    )

    village_boundary_frame = geopandas.GeoDataFrame(
        {
            "village_code": village_frame["village_code"],
            "village_name": village_frame["village_name"],
            "block_code": village_frame["block_code"],
            "boundary_source": village_frame["boundary_source"],
            "geometry": village_frame.geometry.values,
        },
        geometry="geometry",
        crs=village_frame.crs,
    )
    block_output_frame = block_frame[
        ["block_code", "block_name", "district_code", "district_name", "geometry"]
    ]
    district_output_frame = district_frame[
        ["district_code", "district_name", "state_name", "geometry"]
    ]

    village_folder = configuration.village_master_folder
    return [
        write_village_master(master_frame, village_folder),
        write_geojson(village_boundary_frame, village_folder, "village_boundaries.geojson", "village_code"),
        write_geojson(block_output_frame, village_folder, "block_boundaries.geojson", "block_code"),
        write_geojson(district_output_frame, village_folder, "district_boundaries.geojson", "district_code"),
        write_health_facilities(facility_output_frame, configuration.health_facility_folder),
    ]


def _write_sources_record(
    configuration: PreparationConfiguration,
    arguments: argparse.Namespace,
    village_frame: geopandas.GeoDataFrame,
    block_frame: geopandas.GeoDataFrame,
    district_frame: geopandas.GeoDataFrame,
    facility_frame: geopandas.GeoDataFrame,
) -> None:
    retrieved_on = date.today().isoformat()
    boundary_source_value = str(village_frame["boundary_source"].iloc[0])
    source_descriptions = [
        {
            "data": "District and block boundaries",
            "source": f"OpenStreetMap via {configuration.overpass_endpoint_url}",
            "licence": "Open Database Licence (ODbL) 1.0 — attribution required",
            "retrieved": retrieved_on,
        },
        {
            "data": "Health facilities",
            "source": f"OpenStreetMap via {configuration.overpass_endpoint_url}",
            "licence": "Open Database Licence (ODbL) 1.0 — attribution required",
            "retrieved": retrieved_on,
        },
        {
            "data": "Village population, households, scheduled tribe and caste share",
            "source": f"Census of India 2011 Primary Census Abstract: {arguments.census_population_file}",
            "licence": "CHECK AND RECORD — Office of the Registrar General and Census Commissioner, India",
            "retrieved": retrieved_on,
        },
    ]
    if boundary_source_value == "official":
        source_descriptions.append(
            {
                "data": "Village boundary polygons",
                "source": str(arguments.village_boundary_file),
                "licence": "CHECK AND RECORD — see the dataset's own terms",
                "retrieved": retrieved_on,
            }
        )
    else:
        source_descriptions.append(
            {
                "data": "Village boundary polygons",
                "source": "Built as Voronoi cells from OpenStreetMap village and hamlet points, clipped to block boundaries",
                "licence": "Derived from OpenStreetMap — Open Database Licence (ODbL) 1.0",
                "retrieved": retrieved_on,
            }
        )

    estimated_count = int(village_frame["population_is_estimated"].sum())
    summary_lines = [
        f"{len(village_frame)} villages selected across {len(district_frame)} districts "
        f"and {len(block_frame)} blocks.",
        f"Village boundary source: {boundary_source_value}.",
        f"{estimated_count} villages have a population estimated from their block median "
        "(population_is_estimated = true).",
        f"{len(facility_frame)} health facilities.",
        "Match methods: "
        + ", ".join(
            f"{method} {count}"
            for method, count in sorted(village_frame["match_method"].value_counts().items())
        )
        + ".",
    ]
    write_source_record(configuration.source_record_path, source_descriptions, summary_lines)


if __name__ == "__main__":
    raise SystemExit(main())
