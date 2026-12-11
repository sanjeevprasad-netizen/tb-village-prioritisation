"""Check a census or boundary file before running the full preparation.

The most likely reason the preparation stops is a column spelled differently from anything the
readers know. This command says what was recognised, without fetching anything, so a file can be
checked in a second instead of after a long Overpass run.

    python -m tools.reference_data_preparation.inspect_source_file <path> [more paths]
"""

from __future__ import annotations

import sys
from pathlib import Path

from .census_population import (
    _COLUMN_SPELLINGS,
    _map_columns,
    is_data_dissemination_wing_layout,
)
from .village_boundary_file import (
    _BLOCK_COLUMN_SPELLINGS,
    _CODE_COLUMN_SPELLINGS,
    _DISTRICT_COLUMN_SPELLINGS,
    _NAME_COLUMN_SPELLINGS,
    _find_column,
)

_SPREADSHEET_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xls", ".xlsm"}


def inspect_file(file_path: Path) -> bool:
    """Print what the readers recognise in one file. Returns True when it looks usable."""
    print(f"\n{file_path}")
    if not file_path.exists():
        print("  this file does not exist")
        return False

    if file_path.suffix.lower() in _SPREADSHEET_SUFFIXES:
        return _inspect_as_census_file(file_path)
    return _inspect_as_boundary_file(file_path)


def _inspect_as_census_file(file_path: Path) -> bool:
    import pandas

    print("  reading as a census population table")
    try:
        if file_path.suffix.lower() in (".xlsx", ".xls", ".xlsm"):
            frame = pandas.read_excel(file_path, dtype=str, nrows=200)
        else:
            frame = pandas.read_csv(file_path, dtype=str, nrows=200, encoding_errors="replace")
    except Exception as error:  # noqa: BLE001 - this command exists to report the problem
        print(f"  could not be read: {error}")
        return False

    print(f"  {len(frame.columns)} columns, first rows read")

    if is_data_dissemination_wing_layout(frame.columns):
        return _report_data_dissemination_wing_file(file_path)

    column_mapping = _map_columns(frame.columns)
    for standard_name in _COLUMN_SPELLINGS:
        found_column = column_mapping.get(standard_name)
        marker = "found   " if found_column else "MISSING "
        print(f"    {marker} {standard_name:<30} {found_column or ''}")

    missing_required = [name for name in ("village_name", "population") if name not in column_mapping]
    if missing_required:
        print(f"  NOT USABLE: no column recognised as {', '.join(missing_required)}")
        print(f"  the file's columns are: {list(frame.columns)}")
        print("  add the right spelling to _COLUMN_SPELLINGS in census_population.py")
        return False

    if "district_name" in column_mapping:
        district_values = sorted(set(frame[column_mapping["district_name"]].dropna()))[:15]
        print(f"  districts present in the first rows: {district_values}")
    print("  usable as a census population file")
    return True


def _report_data_dissemination_wing_file(file_path: Path) -> bool:
    """Report what the official hierarchical workbook holds, by reading all of its village rows."""
    from .census_population import read_census_population_file
    from .configuration import SourceUnavailableError, StudyAreaConfiguration

    print("  official DDW layout: district, sub-district and village rows in one sheet")
    district_names = StudyAreaConfiguration().district_names
    try:
        frame = read_census_population_file(file_path, district_names, allow_no_district_rows=True)
    except SourceUnavailableError as error:
        print(f"  NOT USABLE: {error}")
        return False

    if frame.empty:
        print(f"  this file holds no village rows for {', '.join(district_names)}")
        print("  it is probably a different district; it will be ignored")
        return False

    for district_name, district_rows in frame.groupby("district_name"):
        block_names = sorted(set(district_rows["subdistrict_name"]))
        print(
            f"    {district_name}: {len(district_rows)} villages, "
            f"{int(district_rows['population'].sum()):,} people, {len(block_names)} blocks"
        )
        print(f"      blocks: {', '.join(block_names)}")
    print("  usable as a census population file")
    return True


def _inspect_as_boundary_file(file_path: Path) -> bool:
    import geopandas

    print("  reading as a village boundary dataset")
    try:
        frame = geopandas.read_file(file_path, rows=200)
    except Exception as error:  # noqa: BLE001 - this command exists to report the problem
        print(f"  could not be read: {error}")
        return False

    print(f"  {len(frame)} features read, coordinate system: {frame.crs}")
    recognised = {
        "village name": _find_column(frame.columns, _NAME_COLUMN_SPELLINGS),
        "official code": _find_column(frame.columns, _CODE_COLUMN_SPELLINGS),
        "block name": _find_column(frame.columns, _BLOCK_COLUMN_SPELLINGS),
        "district name": _find_column(frame.columns, _DISTRICT_COLUMN_SPELLINGS),
    }
    for label, found_column in recognised.items():
        marker = "found   " if found_column else "missing "
        print(f"    {marker} {label:<16} {found_column or ''}")

    if recognised["village name"] is None:
        print(f"  NOT USABLE: no column recognised as the village name")
        print(f"  the file's columns are: {list(frame.columns)}")
        print("  add the right spelling to _NAME_COLUMN_SPELLINGS in village_boundary_file.py")
        return False
    if frame.crs is None:
        print("  NOT USABLE: the file does not say which coordinate system it uses")
        return False

    geometry_types = sorted(set(frame.geometry.geom_type))
    print(f"  geometry types: {geometry_types}")
    if not any(geometry_type.endswith("Polygon") for geometry_type in geometry_types):
        print("  NOT USABLE: village boundaries must be polygons")
        return False
    print("  usable as a village boundary file")
    return True


def main(argument_list: list[str] | None = None) -> int:
    paths = [Path(argument) for argument in (argument_list or sys.argv[1:])]
    if not paths:
        print(__doc__)
        return 2
    results = [inspect_file(path) for path in paths]
    print()
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
