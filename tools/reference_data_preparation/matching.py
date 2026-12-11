"""Joining census population to village points, by official code first and by name second.

A village that cannot be matched keeps its real name and gets an estimated population from the
median of the matched villages in its block, with `population_is_estimated` set to true. That is
the honest option: the village exists, so dropping it would distort the map, but its population is
a guess and the flag says so.
"""

from __future__ import annotations

import pandas

from .name_normalisation import normalise_name, normalise_official_code


def match_census_population_to_villages(
    village_frame: pandas.DataFrame, census_frame: pandas.DataFrame
) -> pandas.DataFrame:
    """Return the village frame with population, households and composition attached.

    Added columns: population, household_count, scheduled_tribe_population_percentage,
    scheduled_caste_population_percentage, population_is_estimated, census_village_code,
    match_method.
    """
    village_frame = village_frame.copy().reset_index(drop=True)

    code_lookup = _build_code_lookup(census_frame)
    name_lookup, ambiguous_names = _build_name_lookup(census_frame)

    matched_records: list[dict] = []
    for village_row in village_frame.itertuples():
        census_record, match_method = _find_census_record(
            village_row, code_lookup, name_lookup, ambiguous_names
        )
        matched_records.append(_record_from_census(census_record, match_method))

    matched_frame = pandas.DataFrame(matched_records, index=village_frame.index)
    combined_frame = pandas.concat([village_frame, matched_frame], axis=1)
    combined_frame = _keep_one_village_per_census_row(combined_frame)
    return _fill_missing_population_from_block_median(combined_frame)


# Which way of matching is trusted most, when two villages claim the same census row.
_MATCH_METHOD_PRIORITY = {
    "OFFICIAL_CODE": 0,
    "NAME_WITHIN_BLOCK": 1,
    "NAME_WITHIN_STUDY_AREA": 2,
}


def _keep_one_village_per_census_row(frame: pandas.DataFrame) -> pandas.DataFrame:
    """Let only one village hold each census row.

    OpenStreetMap often maps a village and one of its hamlets under the same name, and both then
    match the same census village. Leaving both matched would count that village's population
    twice and halve its apparent case rate, so the weaker match is released and treated as having
    no census row of its own.
    """
    frame = frame.copy()
    has_code = frame["census_village_code"].astype(str).str.len() > 0
    if not has_code.any():
        return frame

    best_position_for_code: dict[str, int] = {}
    for position, row in enumerate(frame.to_dict("records")):
        census_code = str(row["census_village_code"])
        if not census_code:
            continue
        current_best = best_position_for_code.get(census_code)
        if current_best is None:
            best_position_for_code[census_code] = position
            continue
        if _match_rank(frame, position) < _match_rank(frame, current_best):
            best_position_for_code[census_code] = position

    kept_positions = set(best_position_for_code.values())
    released_positions = [
        position
        for position in range(len(frame))
        if str(frame.iloc[position]["census_village_code"])
        and position not in kept_positions
    ]
    if not released_positions:
        return frame

    print(
        f"  {len(released_positions)} villages matched a census row already taken by another "
        "village and were released, so no population is counted twice"
    )
    released_index = frame.index[released_positions]
    frame.loc[released_index, "census_village_code"] = ""
    frame.loc[released_index, "match_method"] = "UNMATCHED"
    for census_column in (
        "population",
        "household_count",
        "scheduled_tribe_population_percentage",
        "scheduled_caste_population_percentage",
    ):
        frame.loc[released_index, census_column] = None
    return frame


def _match_rank(frame: pandas.DataFrame, position: int) -> tuple[int, int]:
    """Rank a match: the stronger method wins, then the earlier row, so runs stay repeatable."""
    method = str(frame.iloc[position]["match_method"])
    return (_MATCH_METHOD_PRIORITY.get(method, 9), position)


def _build_code_lookup(census_frame: pandas.DataFrame) -> dict[str, dict]:
    if "village_code" not in census_frame.columns:
        return {}
    lookup: dict[str, dict] = {}
    for census_row in census_frame.to_dict("records"):
        code_key = normalise_official_code(census_row.get("village_code"))
        if code_key and code_key not in lookup:
            lookup[code_key] = census_row
    return lookup


def _build_name_lookup(
    census_frame: pandas.DataFrame,
) -> tuple[dict[tuple[str, str], dict], set[tuple[str, str]]]:
    """Return a lookup from (block name, village name) to a census row, plus the ambiguous keys.

    A key that appears more than once in the same block cannot identify one village, so it is
    recorded as ambiguous and never matched. Guessing between two villages of the same name would
    put the wrong population on the map with no sign that anything is wrong.
    """
    lookup: dict[tuple[str, str], dict] = {}
    ambiguous_keys: set[tuple[str, str]] = set()
    subdistrict_column = (
        "subdistrict_name" if "subdistrict_name" in census_frame.columns else None
    )

    for census_row in census_frame.to_dict("records"):
        block_key = normalise_name(census_row.get(subdistrict_column)) if subdistrict_column else ""
        village_key = normalise_name(census_row.get("village_name"))
        if not village_key:
            continue
        lookup_key = (block_key, village_key)
        if lookup_key in lookup:
            ambiguous_keys.add(lookup_key)
            continue
        lookup[lookup_key] = census_row

    for ambiguous_key in ambiguous_keys:
        lookup.pop(ambiguous_key, None)
    return lookup, ambiguous_keys


def _find_census_record(
    village_row, code_lookup: dict, name_lookup: dict, ambiguous_names: set
) -> tuple[dict | None, str]:
    official_code = normalise_official_code(
        getattr(village_row, "official_code_from_openstreetmap", "")
    )
    if official_code and official_code in code_lookup:
        return code_lookup[official_code], "OFFICIAL_CODE"

    village_key = normalise_name(getattr(village_row, "village_name", ""))
    block_key = normalise_name(getattr(village_row, "block_name", ""))

    exact_key = (block_key, village_key)
    if exact_key in name_lookup:
        return name_lookup[exact_key], "NAME_WITHIN_BLOCK"

    # The census file may not name blocks the way OpenStreetMap does. Fall back to a name match
    # anywhere in the study area, but only when that name is unique across the whole file.
    names_without_block = [
        (key, record) for key, record in name_lookup.items() if key[1] == village_key
    ]
    if len(names_without_block) == 1 and (("", village_key) not in ambiguous_names):
        return names_without_block[0][1], "NAME_WITHIN_STUDY_AREA"

    return None, "UNMATCHED"


def _record_from_census(census_record: dict | None, match_method: str) -> dict:
    if census_record is None:
        return {
            "census_village_code": "",
            "population": None,
            "household_count": None,
            "scheduled_tribe_population_percentage": None,
            "scheduled_caste_population_percentage": None,
            "match_method": match_method,
        }

    population = census_record.get("population")
    return {
        "census_village_code": normalise_official_code(census_record.get("village_code")),
        "population": population,
        "household_count": census_record.get("household_count"),
        "scheduled_tribe_population_percentage": _share_as_percentage(
            census_record.get("scheduled_tribe_population"), population
        ),
        "scheduled_caste_population_percentage": _share_as_percentage(
            census_record.get("scheduled_caste_population"), population
        ),
        "match_method": match_method,
    }


def _share_as_percentage(part_value, whole_value) -> float | None:
    if part_value is None or whole_value in (None, 0):
        return None
    try:
        percentage = 100.0 * float(part_value) / float(whole_value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if percentage < 0:
        return None
    return round(min(percentage, 100.0), 2)


def _fill_missing_population_from_block_median(frame: pandas.DataFrame) -> pandas.DataFrame:
    """Give every unmatched village the median population of the matched villages in its block."""
    frame = frame.copy()
    frame["population_is_estimated"] = frame["population"].isna()

    block_medians = frame.groupby("block_code")["population"].median()
    study_area_median = frame["population"].median()
    if pandas.isna(study_area_median):
        study_area_median = 500.0  # Every village is unmatched; the caller reports this loudly.

    def population_for_row(row):
        if not pandas.isna(row["population"]):
            return float(row["population"])
        block_median = block_medians.get(row["block_code"])
        if block_median is not None and not pandas.isna(block_median):
            return float(block_median)
        return float(study_area_median)

    frame["population"] = frame.apply(population_for_row, axis=1).round().astype(int)
    # A nullable integer type, so that a household count of 116 is written as "116" rather than
    # "116.0" while a village with no count stays empty.
    frame["household_count"] = pandas.to_numeric(
        frame["household_count"], errors="coerce"
    ).round().astype("Int64")
    return frame
