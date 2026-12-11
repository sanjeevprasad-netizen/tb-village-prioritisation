"""Writing the five reference files the pipeline ingests.

The column order of `village_master.csv` and `health_facilities.csv` matches the bronze tables in
`sql/02_bronze.sql`, so that ingestion can load them without any renaming.
"""

from __future__ import annotations

from pathlib import Path

import geopandas
import pandas

VILLAGE_MASTER_COLUMNS = (
    "village_code",
    "village_name",
    "block_code",
    "block_name",
    "district_code",
    "district_name",
    "state_name",
    "population",
    "household_count",
    "scheduled_tribe_population_percentage",
    "scheduled_caste_population_percentage",
    "population_is_estimated",
    "latitude",
    "longitude",
    "boundary_source",
)

HEALTH_FACILITY_COLUMNS = (
    "facility_name",
    "facility_type",
    "openstreetmap_identifier",
    "latitude",
    "longitude",
)


def write_village_master(frame: pandas.DataFrame, output_folder: Path) -> Path:
    output_folder.mkdir(parents=True, exist_ok=True)
    output_path = output_folder / "village_master.csv"
    ordered_frame = frame[list(VILLAGE_MASTER_COLUMNS)].sort_values("village_code")
    ordered_frame.to_csv(output_path, index=False)
    return output_path


def write_health_facilities(frame: pandas.DataFrame, output_folder: Path) -> Path:
    output_folder.mkdir(parents=True, exist_ok=True)
    output_path = output_folder / "health_facilities.csv"
    ordered_frame = frame[list(HEALTH_FACILITY_COLUMNS)].sort_values("openstreetmap_identifier")
    ordered_frame.to_csv(output_path, index=False)
    return output_path


def write_geojson(
    frame: geopandas.GeoDataFrame, output_folder: Path, file_name: str, sort_column: str
) -> Path:
    """Write a GeoJSON file in EPSG:4326, with rows in a fixed order so runs can be compared."""
    output_folder.mkdir(parents=True, exist_ok=True)
    output_path = output_folder / file_name
    output_frame = frame.to_crs("EPSG:4326").sort_values(sort_column).reset_index(drop=True)
    if output_path.exists():
        output_path.unlink()
    output_frame.to_file(output_path, driver="GeoJSON")
    return output_path


def write_source_record(
    output_path: Path,
    source_descriptions: list[dict[str, str]],
    summary_lines: list[str],
) -> Path:
    """Record where each piece of data came from, for docs/assumptions.md."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Reference data sources",
        "",
        "Written by `python -m tools.reference_data_preparation`. Each licence below must be",
        "checked against the source before the data is used outside this project.",
        "",
        "| Data | Source | Licence | Retrieved |",
        "|---|---|---|---|",
    ]
    for description in source_descriptions:
        lines.append(
            f"| {description['data']} | {description['source']} | "
            f"{description['licence']} | {description['retrieved']} |"
        )
    lines.extend(["", "## What this run produced", ""])
    lines.extend(f"- {line}" for line in summary_lines)
    lines.append("")
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path
