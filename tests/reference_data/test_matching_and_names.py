"""Tests for name normalisation and for joining census population onto villages."""

from __future__ import annotations

import pandas
import pytest

from tools.reference_data_preparation.matching import match_census_population_to_villages
from tools.reference_data_preparation.name_normalisation import (
    normalise_name,
    normalise_official_code,
)


def test_normalise_name_removes_case_punctuation_and_accents():
    assert normalise_name("Bundu") == "BUNDU"
    assert normalise_name("  bundu  ") == "BUNDU"
    assert normalise_name("Hesa-Piri") == "HESA PIRI"
    assert normalise_name("Khūntī") == "KHUNTI"
    assert normalise_name("Tamar (Part)") == "TAMAR PART"
    assert normalise_name(None) == ""


def test_normalise_name_keeps_distinguishing_words():
    # Two real villages that differ only by a suffix must stay different.
    assert normalise_name("Chatra Kalan") != normalise_name("Chatra Khurd")


def test_normalise_official_code_handles_leading_zeros_and_spreadsheet_floats():
    assert normalise_official_code("0343001") == "343001"
    assert normalise_official_code("343001.0") == "343001"
    assert normalise_official_code(" 343001 ") == "343001"
    assert normalise_official_code("OSM12345") == "OSM12345"
    assert normalise_official_code(None) == ""


def build_village_frame() -> pandas.DataFrame:
    return pandas.DataFrame(
        [
            {
                "village_name": "Bundu",
                "block_name": "Bundu",
                "block_code": "B1",
                "official_code_from_openstreetmap": "343001",
            },
            {
                "village_name": "Hesa Piri",
                "block_name": "Bundu",
                "block_code": "B1",
                "official_code_from_openstreetmap": "",
            },
            {
                "village_name": "Nowhere",
                "block_name": "Bundu",
                "block_code": "B1",
                "official_code_from_openstreetmap": "",
            },
            {
                "village_name": "Twice Named",
                "block_name": "Tamar",
                "block_code": "B2",
                "official_code_from_openstreetmap": "",
            },
        ]
    )


def build_census_frame() -> pandas.DataFrame:
    return pandas.DataFrame(
        [
            {
                "village_code": "343001",
                "village_name": "Bundu Town",
                "subdistrict_name": "Bundu",
                "population": 1200.0,
                "household_count": 240.0,
                "scheduled_tribe_population": 600.0,
                "scheduled_caste_population": 120.0,
            },
            {
                "village_code": "343002",
                "village_name": "Hesa-Piri",
                "subdistrict_name": "Bundu",
                "population": 800.0,
                "household_count": 160.0,
                "scheduled_tribe_population": 400.0,
                "scheduled_caste_population": 80.0,
            },
            {
                "village_code": "343003",
                "village_name": "Twice Named",
                "subdistrict_name": "Tamar",
                "population": 500.0,
                "household_count": 100.0,
                "scheduled_tribe_population": 250.0,
                "scheduled_caste_population": 50.0,
            },
            {
                "village_code": "343004",
                "village_name": "Twice Named",
                "subdistrict_name": "Tamar",
                "population": 900.0,
                "household_count": 180.0,
                "scheduled_tribe_population": 450.0,
                "scheduled_caste_population": 90.0,
            },
        ]
    )


def test_official_code_match_wins_even_when_the_names_differ():
    result = match_census_population_to_villages(build_village_frame(), build_census_frame())
    bundu_row = result[result["village_name"] == "Bundu"].iloc[0]
    assert bundu_row["match_method"] == "OFFICIAL_CODE"
    assert bundu_row["population"] == 1200
    assert bundu_row["population_is_estimated"] is False or not bundu_row["population_is_estimated"]


def test_name_within_block_match_handles_punctuation_differences():
    result = match_census_population_to_villages(build_village_frame(), build_census_frame())
    hesa_row = result[result["village_name"] == "Hesa Piri"].iloc[0]
    assert hesa_row["match_method"] == "NAME_WITHIN_BLOCK"
    assert hesa_row["population"] == 800
    assert hesa_row["scheduled_tribe_population_percentage"] == pytest.approx(50.0)


def test_a_name_that_appears_twice_in_one_block_is_never_matched():
    result = match_census_population_to_villages(build_village_frame(), build_census_frame())
    ambiguous_row = result[result["village_name"] == "Twice Named"].iloc[0]
    assert ambiguous_row["match_method"] == "UNMATCHED"
    assert bool(ambiguous_row["population_is_estimated"]) is True


def test_unmatched_village_takes_the_median_population_of_its_block():
    result = match_census_population_to_villages(build_village_frame(), build_census_frame())
    unmatched_row = result[result["village_name"] == "Nowhere"].iloc[0]
    assert bool(unmatched_row["population_is_estimated"]) is True
    # The matched villages in block B1 have 1200 and 800, so the median is 1000.
    assert unmatched_row["population"] == 1000


def test_every_village_ends_with_a_positive_whole_number_population():
    result = match_census_population_to_villages(build_village_frame(), build_census_frame())
    assert len(result) == 4
    assert result["population"].gt(0).all()
    assert result["population"].map(lambda value: float(value).is_integer()).all()


def test_two_villages_cannot_share_one_census_row():
    """A village and a hamlet of the same name must not both take that village's population."""
    village_frame = pandas.DataFrame(
        [
            {
                "village_name": "Bundu", "block_name": "Bundu", "block_code": "B1",
                "official_code_from_openstreetmap": "",
            },
            {
                "village_name": "Bundu", "block_name": "Bundu", "block_code": "B1",
                "official_code_from_openstreetmap": "",
            },
        ]
    )
    census_frame = pandas.DataFrame(
        [
            {
                "village_code": "343001", "village_name": "Bundu", "subdistrict_name": "Bundu",
                "population": 1200.0, "household_count": 240.0,
                "scheduled_tribe_population": 600.0, "scheduled_caste_population": 120.0,
            }
        ]
    )

    result = match_census_population_to_villages(village_frame, census_frame)
    matched_rows = result[result["match_method"] != "UNMATCHED"]
    assert len(matched_rows) == 1
    assert matched_rows.iloc[0]["population"] == 1200
    # The census population is used once, not twice.
    assert (result["census_village_code"] != "").sum() == 1
    assert bool(result.iloc[1]["population_is_estimated"]) is True


def test_a_stronger_match_keeps_the_census_row():
    """When two villages claim one row, the one matched by official code wins."""
    village_frame = pandas.DataFrame(
        [
            {
                "village_name": "Bundu", "block_name": "Bundu", "block_code": "B1",
                "official_code_from_openstreetmap": "",
            },
            {
                "village_name": "Something Else", "block_name": "Bundu", "block_code": "B1",
                "official_code_from_openstreetmap": "343001",
            },
        ]
    )
    census_frame = pandas.DataFrame(
        [
            {
                "village_code": "343001", "village_name": "Bundu", "subdistrict_name": "Bundu",
                "population": 1200.0, "household_count": 240.0,
                "scheduled_tribe_population": 600.0, "scheduled_caste_population": 120.0,
            }
        ]
    )

    result = match_census_population_to_villages(village_frame, census_frame)
    assert result.iloc[1]["match_method"] == "OFFICIAL_CODE"
    assert result.iloc[0]["match_method"] == "UNMATCHED"
