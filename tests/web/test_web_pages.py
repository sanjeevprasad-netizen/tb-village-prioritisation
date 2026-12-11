"""Checks that tie the page to the API, so the two cannot drift apart unnoticed.

A browser is needed to judge whether the map looks right, and the phone checklist in
docs/phone_usability_checklist.md covers that. What can be checked here is everything that would
silently break: an endpoint the page calls that no longer exists, an element the script reaches
for that is no longer in the markup, a band colour that no longer matches the specification.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WEB_FOLDER = PROJECT_ROOT / "web"

# Section 12.3.
EXPECTED_BAND_COLOURS = {
    "LOW": "#fee8c8",
    "MODERATE": "#fdbb84",
    "HIGH": "#ef6548",
    "CRITICAL": "#990000",
    "INSUFFICIENT_DATA": "#bdbdbd",
}
EXPECTED_HOTSPOT_OUTLINE = "#1f3a93"


@pytest.fixture(scope="module")
def script_text() -> str:
    return (WEB_FOLDER / "application.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def page_text() -> str:
    return (WEB_FOLDER / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def style_text() -> str:
    return (WEB_FOLDER / "style.css").read_text(encoding="utf-8")


def test_the_web_folder_holds_the_files_the_specification_names():
    for file_name in ("index.html", "application.js", "style.css", "status.html"):
        assert (WEB_FOLDER / file_name).is_file(), f"{file_name} is missing"


def test_every_endpoint_the_page_calls_exists_in_the_api(script_text):
    """The page and the API are deployed together, so a renamed endpoint must fail here."""
    from tb_prioritisation.api.main import application

    api_routes = {route.path for route in application.routes}
    called = set(re.findall(r"""fetchJson\(`?["']?(/api/[A-Za-z/._-]+)""", script_text))

    # A call built from a template string, such as `/api/villages/${identifier}`, is captured up
    # to the inserted value. Those stand for the API's parameterised route.
    parameterised = {path for path in called if path.endswith("/")}
    called -= parameterised
    assert parameterised == {"/api/villages/"}, (
        f"unexpected templated calls: {parameterised}"
    )
    assert "/api/villages/{village_identifier}" in api_routes

    for path in called:
        assert path in api_routes, f"the page calls {path}, which the API does not serve"


def test_the_csv_export_uses_the_endpoint_that_exists(script_text):
    from tb_prioritisation.api.main import application

    assert "/api/followup-list.csv" in script_text
    assert "/api/followup-list.csv" in {route.path for route in application.routes}


def test_every_element_the_script_reaches_for_is_in_the_page(script_text, page_text):
    referenced = set(re.findall(r"""element\(["']([A-Za-z0-9_-]+)["']\)""", script_text))
    defined = set(re.findall(r"""id=["']([A-Za-z0-9_-]+)["']""", page_text))
    missing = referenced - defined
    assert not missing, f"the script reaches for elements that are not in the page: {missing}"


def test_the_band_colours_match_the_specification(script_text, style_text):
    for band, colour in EXPECTED_BAND_COLOURS.items():
        assert colour in script_text, f"{band} colour {colour} is not in the script"
        assert colour in style_text, f"{band} colour {colour} is not in the stylesheet"
    assert EXPECTED_HOTSPOT_OUTLINE in script_text
    assert EXPECTED_HOTSPOT_OUTLINE in style_text


def test_the_band_is_always_written_out_as_text_as_well_as_shown_as_colour(script_text):
    """Colour alone must not carry meaning, for readers who cannot tell these colours apart."""
    assert "BAND_LABELS" in script_text
    for band in EXPECTED_BAND_COLOURS:
        assert re.search(rf"{band}:\s*\"", script_text), f"{band} has no written label"


def test_the_map_is_held_inside_the_study_area(script_text):
    """Panning away would ask OpenStreetMap for tiles the project has no reason to fetch."""
    assert "maxBounds" in script_text
    assert "maxBoundsViscosity: 1" in script_text
    assert "setMinZoom" in script_text
    assert "fitBounds" in script_text
    assert "pad(0.1)" in script_text


def test_the_hotspot_layer_shows_three_confidence_levels(script_text):
    for classification in ("HOT_99", "HOT_95", "HOT_90"):
        assert classification in script_text
    weights = re.search(r"HOTSPOT_WEIGHTS\s*=\s*\{([^}]*)\}", script_text).group(1)
    assert len(set(re.findall(r":\s*(\d+)", weights))) == 3, "the three levels share line weights"


def test_insufficient_data_villages_are_drawn_differently_not_just_greyed(script_text):
    assert "dashArray" in script_text
    assert "INSUFFICIENT_DATA" in script_text


def test_the_page_says_the_data_is_synthetic(page_text):
    assert "Synthetic data" in page_text
    assert "invented" in page_text


def test_the_page_reports_which_run_it_is_showing(script_text):
    assert "reporting_month" in script_text
    assert "pipeline_run_identifier" in script_text
    assert "published_at" in script_text


def test_the_phone_layout_meets_the_checklist(style_text):
    assert "@media (max-width: 767px)" in style_text
    assert "--tap-target: 44px" in style_text
    assert "overflow-x: hidden" in style_text
    phone_block = style_text.split("@media (max-width: 767px)")[1]
    assert ".phone-tabs" in phone_block, "the Map and List tabs are not set up for phones"
    assert "position: fixed" in phone_block, "the detail panel is not a bottom sheet on a phone"
    assert ".filter-bar.filters-open" in style_text, "filters do not collapse behind a button"


def test_the_list_and_the_map_are_driven_by_one_filtered_set(script_text):
    """The map dims what the list excludes, rather than filtering separately and risking a split."""
    assert "visibleIdentifiers" in script_text
    assert "dimVillagesOutsideFilter" in script_text
    assert script_text.count("/api/villages?") == 1, "the list is fetched from more than one place"


def test_the_export_carries_the_filters_that_are_on_screen(script_text):
    export_line = next(
        line for line in script_text.splitlines() if "followup-list.csv" in line
    )
    assert "currentFilterParameters()" in export_line


def test_the_status_page_reports_runs_and_quarantine():
    status_text = (WEB_FOLDER / "status.html").read_text(encoding="utf-8")
    assert "/api/operations/runs" in status_text
    assert "open_rejected_files" in status_text
    assert "open_rejected_records" in status_text


def test_the_api_serves_the_page_itself():
    from tb_prioritisation.api.main import WEB_FOLDER as served_folder

    assert served_folder.name == "web"
