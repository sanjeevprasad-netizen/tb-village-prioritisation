"""Reading village population from a Census of India 2011 Primary Census Abstract file.

The Primary Census Abstract is published by the Office of the Registrar General and Census
Commissioner, India. It is not fetched automatically: the published files sit behind a catalogue
with unstable download links, and the licence has to be read by a person rather than assumed. The
tool therefore takes the file as a command line argument and reads it from disk.

Column names differ between the official workbook, state extracts and the various republished
copies, so the reader recognises each needed column by a list of known spellings instead of
expecting one fixed layout.
"""

from __future__ import annotations

from pathlib import Path

import pandas

from .configuration import SourceUnavailableError
from .name_normalisation import normalise_name, normalise_official_code

# Known spellings for each column the tool needs, compared after name normalisation.
_COLUMN_SPELLINGS: dict[str, tuple[str, ...]] = {
    "village_code": (
        "VILLAGE CODE", "TOWN VILLAGE WARD CODE", "SUBDISTRICT VILLAGE CODE", "VILL CODE",
        "TV CODE", "TOWN VILLAGE CODE", "VILLAGE CODE 2011", "AREA CODE", "VILLAGECODE",
    ),
    "village_name": (
        "AREA NAME", "VILLAGE NAME", "NAME", "TOWN VILLAGE WARD NAME", "VILLAGENAME",
    ),
    "subdistrict_name": (
        "SUBDISTRICT NAME", "SUB DISTRICT NAME", "TEHSIL NAME", "BLOCK NAME", "SUBDISTRICT",
        "SUB DISTT NAME",
    ),
    "subdistrict_code": (
        "SUBDISTRICT CODE", "SUB DISTRICT CODE", "TEHSIL CODE", "SUBDISTT CODE", "SUB DISTT CODE",
    ),
    "district_name": ("DISTRICT NAME", "DISTRICT", "DISTT NAME"),
    "district_code": ("DISTRICT CODE", "DISTT CODE"),
    "residence_type": ("TRU", "RESIDENCE", "TOTAL RURAL URBAN", "RURAL URBAN"),
    "population": (
        "TOT P", "TOTAL POPULATION PERSON", "POPULATION TOTAL", "TOT POPULATION",
        "TOTAL POPULATION", "TOT P 2011", "P TOT",
    ),
    "household_count": (
        "NO HH", "NUMBER OF HOUSEHOLDS", "TOTAL NUMBER OF HOUSEHOLDS", "HOUSEHOLDS", "NO OF HH",
    ),
    "scheduled_tribe_population": (
        "P ST", "TOTAL ST POPULATION", "ST POPULATION", "SCHEDULED TRIBE POPULATION", "TOT ST",
    ),
    "scheduled_caste_population": (
        "P SC", "TOTAL SC POPULATION", "SC POPULATION", "SCHEDULED CASTE POPULATION", "TOT SC",
    ),
}

_REQUIRED_COLUMNS = ("village_name", "population")

# The official workbook published by the Data Dissemination Wing (file names beginning DDW_PCA)
# is hierarchical rather than flat. One file holds district, sub-district and village rows
# together, marked by a `Level` column, and `Name` holds whichever of those the row describes.
# `District`, `Subdistt` and `Town/Village` hold codes, not names, so district and block names
# have to be read from the district and sub-district rows and carried down to the villages.
_DDW_REQUIRED_COLUMNS = ("STATE", "DISTRICT", "SUBDISTT", "TOWN VILLAGE", "LEVEL", "NAME")
_DDW_COLUMN_FOR_STANDARD_NAME = {
    "district_code": "DISTRICT",
    "subdistrict_code": "SUBDISTT",
    "village_code": "TOWN VILLAGE",
    "village_name": "NAME",
    "residence_type": "TRU",
    "population": "TOT P",
    "household_count": "NO HH",
    "scheduled_tribe_population": "P ST",
    "scheduled_caste_population": "P SC",
}
_DDW_DISTRICT_LEVEL = "DISTRICT"
_DDW_SUBDISTRICT_LEVEL = "SUB DISTRICT"
_DDW_VILLAGE_LEVEL = "VILLAGE"


def is_data_dissemination_wing_layout(columns) -> bool:
    """Return True when the file is the official hierarchical DDW_PCA workbook."""
    normalised_columns = {normalise_name(column) for column in columns}
    return all(required in normalised_columns for required in _DDW_REQUIRED_COLUMNS)


def _prepare_data_dissemination_wing_frame(raw_frame: pandas.DataFrame) -> pandas.DataFrame:
    """Turn the hierarchical workbook into one flat row per village.

    District and sub-district names come from the rows that describe them, matched by code, so
    that every village row carries the names the rest of the tool matches on.
    """
    original_column_for = {normalise_name(column): column for column in raw_frame.columns}
    column = {
        standard_name: original_column_for[normalised_name]
        for standard_name, normalised_name in _DDW_COLUMN_FOR_STANDARD_NAME.items()
        if normalised_name in original_column_for
    }

    level_column = original_column_for["LEVEL"]
    normalised_level = raw_frame[level_column].map(normalise_name)

    district_names: dict[str, str] = {}
    for row in raw_frame[normalised_level == _DDW_DISTRICT_LEVEL].to_dict("records"):
        district_code = normalise_official_code(row[column["district_code"]])
        name_value = str(row[column["village_name"]]).strip()
        if district_code and name_value:
            district_names.setdefault(district_code, name_value)

    subdistrict_names: dict[tuple[str, str], str] = {}
    for row in raw_frame[normalised_level == _DDW_SUBDISTRICT_LEVEL].to_dict("records"):
        key = (
            normalise_official_code(row[column["district_code"]]),
            normalise_official_code(row[column["subdistrict_code"]]),
        )
        name_value = str(row[column["village_name"]]).strip()
        if all(key) and name_value:
            subdistrict_names.setdefault(key, name_value)

    village_frame = raw_frame[normalised_level == _DDW_VILLAGE_LEVEL].copy()
    if village_frame.empty:
        raise SourceUnavailableError(
            "The workbook has no rows at VILLAGE level, only district or sub-district totals. "
            "Download the town, village and ward level abstract (PCA TV)."
        )

    district_codes = village_frame[column["district_code"]].map(normalise_official_code)
    subdistrict_codes = village_frame[column["subdistrict_code"]].map(normalise_official_code)

    flat_frame = pandas.DataFrame(
        {
            standard_name: village_frame[source_column]
            for standard_name, source_column in column.items()
        }
    )
    flat_frame["district_code"] = district_codes.values
    flat_frame["subdistrict_code"] = subdistrict_codes.values
    flat_frame["district_name"] = [
        district_names.get(district_code, "") for district_code in district_codes
    ]
    flat_frame["subdistrict_name"] = [
        subdistrict_names.get((district_code, subdistrict_code), "")
        for district_code, subdistrict_code in zip(district_codes, subdistrict_codes)
    ]
    return flat_frame


def read_census_population_files(
    file_paths: list[Path], district_names: tuple[str, ...]
) -> pandas.DataFrame:
    """Read one or more census files and return their village rows together.

    The Primary Census Abstract is published one district at a time, so the study area usually
    needs two files. Rows for the same village code in more than one file are kept once.
    """
    if not file_paths:
        raise SourceUnavailableError("No census population file was given.")

    frames = []
    for file_path in file_paths:
        frame = read_census_population_file(file_path, district_names, allow_no_district_rows=True)
        print(f"  {len(frame)} village rows from {file_path.name}")
        frames.append(frame)

    combined_frame = pandas.concat(frames, ignore_index=True)
    if "village_code" in combined_frame.columns:
        before_count = len(combined_frame)
        combined_frame = combined_frame[
            ~(combined_frame["village_code"].ne("") & combined_frame["village_code"].duplicated())
        ]
        removed_count = before_count - len(combined_frame)
        if removed_count:
            print(f"  {removed_count} rows repeated across files were kept once")

    if combined_frame.empty:
        raise SourceUnavailableError(
            "None of the census files holds village rows for "
            f"{', '.join(district_names)}. Nothing has been written."
        )
    _warn_about_missing_districts(combined_frame, district_names)
    return combined_frame.reset_index(drop=True)


def _warn_about_missing_districts(
    frame: pandas.DataFrame, district_names: tuple[str, ...]
) -> None:
    if "district_name" not in frame.columns:
        return
    present = {normalise_name(name) for name in frame["district_name"].dropna()}
    missing = [name for name in district_names if normalise_name(name) not in present]
    if missing:
        print(
            f"  WARNING: no census rows for {', '.join(missing)}. Villages there will all get an "
            "estimated population. Download that district's file as well."
        )


def read_census_population_file(
    file_path: Path,
    district_names: tuple[str, ...],
    allow_no_district_rows: bool = False,
) -> pandas.DataFrame:
    """Return one row per village in the wanted districts, with population and composition.

    Raises SourceUnavailableError when the file cannot be read, when a needed column is not
    recognised, or when the wanted districts are not present.
    """
    if not file_path.exists():
        raise SourceUnavailableError(
            f"The census population file {file_path} does not exist. Download the Census 2011 "
            "Primary Census Abstract for Jharkhand at village level from censusindia.gov.in and "
            "pass it with --census-population-file."
        )

    raw_frame = _read_table(file_path)

    if is_data_dissemination_wing_layout(raw_frame.columns):
        print(f"  {file_path.name}: official DDW layout, reading village rows from the hierarchy")
        selected_frame = _prepare_data_dissemination_wing_frame(raw_frame)
    else:
        column_mapping = _map_columns(raw_frame.columns)
        missing_required = [name for name in _REQUIRED_COLUMNS if name not in column_mapping]
        if missing_required:
            raise SourceUnavailableError(
                f"The census file {file_path.name} has no column recognised as "
                f"{', '.join(missing_required)}. Its columns are: {list(raw_frame.columns)[:30]}. "
                "Add the spelling used by this file to _COLUMN_SPELLINGS in census_population.py."
            )
        selected_frame = pandas.DataFrame(
            {
                standard_name: raw_frame[source_column]
                for standard_name, source_column in column_mapping.items()
            }
        )

    selected_frame = _keep_rural_rows(selected_frame)
    selected_frame = _keep_wanted_districts(
        selected_frame, district_names, file_path, allow_no_district_rows
    )
    selected_frame = _clean_values(selected_frame)

    if selected_frame.empty and not allow_no_district_rows:
        raise SourceUnavailableError(
            f"The census file {file_path.name} has no village rows for "
            f"{', '.join(district_names)} after filtering. Nothing has been written."
        )
    return selected_frame.reset_index(drop=True)


def _read_table(file_path: Path) -> pandas.DataFrame:
    suffix = file_path.suffix.lower()
    try:
        if suffix in (".xlsx", ".xls", ".xlsm"):
            return pandas.read_excel(file_path, dtype=str)
        return pandas.read_csv(file_path, dtype=str, encoding_errors="replace")
    except Exception as error:  # noqa: BLE001 - the cause is reported to the person running it
        raise SourceUnavailableError(
            f"The census file {file_path} could not be read: {error}"
        ) from error


def _map_columns(columns) -> dict[str, str]:
    normalised_to_original = {normalise_name(column): column for column in columns}
    mapping: dict[str, str] = {}
    for standard_name, spellings in _COLUMN_SPELLINGS.items():
        for spelling in spellings:
            original_column = normalised_to_original.get(normalise_name(spelling))
            if original_column is not None:
                mapping[standard_name] = original_column
                break
    return mapping


def _keep_rural_rows(frame: pandas.DataFrame) -> pandas.DataFrame:
    """Keep only rural rows when the file marks town, rural and urban rows separately.

    The Primary Census Abstract repeats each area as a total row and as rural and urban rows.
    Villages are the rural rows; keeping the totals as well would double-count them.
    """
    if "residence_type" not in frame.columns:
        return frame
    normalised_residence = frame["residence_type"].map(normalise_name)
    rural_rows = frame[normalised_residence == "RURAL"]
    return rural_rows if not rural_rows.empty else frame


def _keep_wanted_districts(
    frame: pandas.DataFrame,
    district_names: tuple[str, ...],
    file_path: Path,
    allow_no_district_rows: bool = False,
) -> pandas.DataFrame:
    if "district_name" not in frame.columns:
        print(
            f"  the census file {file_path.name} has no district column; "
            "all of its rows are used and matching relies on block and village names"
        )
        return frame
    wanted_normalised = {normalise_name(name) for name in district_names}
    normalised_district = frame["district_name"].map(normalise_name)
    kept_frame = frame[normalised_district.isin(wanted_normalised)]
    if kept_frame.empty and not allow_no_district_rows:
        present_districts = sorted(set(normalised_district.dropna()))[:20]
        raise SourceUnavailableError(
            f"The census file {file_path.name} contains no rows for "
            f"{', '.join(district_names)}. Districts present include: {present_districts}."
        )
    return kept_frame


def _clean_values(frame: pandas.DataFrame) -> pandas.DataFrame:
    cleaned_frame = frame.copy()
    for numeric_column in (
        "population",
        "household_count",
        "scheduled_tribe_population",
        "scheduled_caste_population",
    ):
        if numeric_column in cleaned_frame.columns:
            cleaned_frame[numeric_column] = pandas.to_numeric(
                cleaned_frame[numeric_column].astype(str).str.replace(",", "", regex=False),
                errors="coerce",
            )
    for code_column in ("village_code", "subdistrict_code", "district_code"):
        if code_column in cleaned_frame.columns:
            cleaned_frame[code_column] = cleaned_frame[code_column].map(normalise_official_code)
    for name_column in ("village_name", "subdistrict_name", "district_name"):
        if name_column in cleaned_frame.columns:
            cleaned_frame[name_column] = cleaned_frame[name_column].astype(str).str.strip()

    cleaned_frame = cleaned_frame[cleaned_frame["population"].notna()]
    cleaned_frame = cleaned_frame[cleaned_frame["population"] > 0]
    return cleaned_frame
