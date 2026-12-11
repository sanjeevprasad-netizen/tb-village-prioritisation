"""Tests for every endpoint in section 11: shapes, filters, sorting and the CSV export."""

from __future__ import annotations

import csv
import io

import pytest

from tb_prioritisation.api.follow_up_list import CSV_COLUMNS

RUN_FIELDS = ("pipeline_run_identifier", "reporting_month", "published_at")


def village_names(payload: dict) -> list[str]:
    return [village["village_name"] for village in payload["villages"]]


# --- every data endpoint says which run it answered from --------------------------------------------

@pytest.mark.parametrize(
    "path",
    [
        "/api/summary",
        "/api/villages",
        "/api/villages/1",
        "/api/map/clusters",
    ],
)
def test_the_response_names_the_published_run(client, path):
    """A map that does not say how old it is invites someone to act on last month's picture."""
    payload = client.get(path).json()
    for field_name in RUN_FIELDS:
        assert field_name in payload, f"{path} does not report {field_name}"
    assert payload["reporting_month"] == "2026-11-01"
    assert payload["pipeline_run_identifier"] == 7


def test_nothing_is_served_before_a_run_is_published(client_without_published_run):
    response = client_without_published_run.get("/api/villages")
    assert response.status_code == 503
    assert "nothing to show" in response.json()["detail"]


# --- summary -------------------------------------------------------------------------------------

def test_the_summary_counts_bands_and_flags(client):
    payload = client.get("/api/summary").json()
    assert payload["village_count"] == 6
    assert payload["band_counts"] == {
        "CRITICAL": 1, "HIGH": 1, "MODERATE": 1, "LOW": 2, "INSUFFICIENT_DATA": 1,
    }
    assert payload["stale_village_count"] == 1
    assert payload["insufficient_data_village_count"] == 1
    assert payload["hotspot_village_count"] == 2  # HOT_95 and HOT_90


def test_the_summary_carries_what_the_map_needs_to_start(client):
    payload = client.get("/api/summary").json()
    assert payload["map_extent"] == [85.0, 23.0, 85.8, 23.4]
    assert payload["tile_url"].startswith("https://")
    assert "OpenStreetMap" in payload["tile_attribution"]
    assert payload["districts"][0]["district_name"] == "Khunti"
    assert payload["districts"][0]["blocks"] == ["Murhu", "Torpa"]


# --- the follow-up list --------------------------------------------------------------------------

def test_the_list_is_ranked_with_unranked_villages_last(client):
    """A village with too little data must never float to the top of a list of places to visit."""
    payload = client.get("/api/villages").json()
    assert village_names(payload) == [
        "Sarle", "Siram", "Murhu", "Torpa", "Aaronpur", "Zedville",
    ]
    assert payload["villages"][-1]["overall_rank"] is None


def test_filtering_by_district(client):
    payload = client.get("/api/villages", params={"district": "Khunti"}).json()
    assert payload["village_count"] == 4
    assert all(v["district_name"] == "Khunti" for v in payload["villages"])


def test_filtering_by_block(client):
    payload = client.get("/api/villages", params={"block": "Torpa"}).json()
    assert sorted(village_names(payload)) == ["Aaronpur", "Torpa"]


def test_filtering_by_one_band(client):
    payload = client.get("/api/villages", params={"band": "LOW"}).json()
    assert sorted(village_names(payload)) == ["Aaronpur", "Torpa"]


def test_filtering_by_several_bands(client):
    payload = client.get("/api/villages", params=[("band", "CRITICAL"), ("band", "HIGH")]).json()
    assert sorted(village_names(payload)) == ["Sarle", "Siram"]


def test_filtering_by_minimum_score(client):
    payload = client.get("/api/villages", params={"minimum_score": 45}).json()
    assert sorted(village_names(payload)) == ["Murhu", "Sarle", "Siram"]


def test_filtering_to_stale_villages(client):
    payload = client.get("/api/villages", params={"stale_only": True}).json()
    assert village_names(payload) == ["Siram"]


def test_filtering_to_hotspots(client):
    payload = client.get("/api/villages", params={"hotspot_only": True}).json()
    assert sorted(village_names(payload)) == ["Murhu", "Sarle"]


def test_filtering_to_villages_that_need_data(client):
    payload = client.get("/api/villages", params={"insufficient_data_only": True}).json()
    assert village_names(payload) == ["Zedville"]


def test_searching_matches_name_block_district_and_code(client):
    assert village_names(client.get("/api/villages", params={"search": "sar"}).json()) == ["Sarle"]
    assert len(client.get("/api/villages", params={"search": "Burmu"}).json()["villages"]) == 2
    assert village_names(client.get("/api/villages", params={"search": "374004"}).json()) == [
        "Zedville"
    ]


def test_filters_combine(client):
    payload = client.get(
        "/api/villages", params={"district": "Khunti", "band": "LOW", "minimum_score": 18}
    ).json()
    assert village_names(payload) == ["Torpa"]


@pytest.mark.parametrize(
    "sort_by, expected_first",
    [("score", "Aaronpur"), ("village", "Aaronpur"), ("population", "Aaronpur"), ("rank", "Sarle")],
)
def test_sorting_ascending(client, sort_by, expected_first):
    payload = client.get("/api/villages", params={"sort_by": sort_by}).json()
    assert payload["villages"][0]["village_name"] == expected_first


def test_sorting_descending(client):
    payload = client.get(
        "/api/villages", params={"sort_by": "score", "sort_direction": "descending"}
    ).json()
    assert payload["villages"][0]["village_name"] == "Sarle"


def test_unranked_villages_stay_last_in_both_directions(client):
    for direction in ("ascending", "descending"):
        payload = client.get(
            "/api/villages", params={"sort_by": "score", "sort_direction": direction}
        ).json()
        assert payload["villages"][-1]["village_name"] == "Zedville"


def test_an_unknown_sort_field_is_refused(client):
    """Anything not on the list is refused rather than passed through to the database."""
    response = client.get("/api/villages", params={"sort_by": "population; DROP TABLE"})
    assert response.status_code == 400
    assert "cannot be sorted on" in response.json()["detail"]


# --- village detail -------------------------------------------------------------------------------

def test_the_detail_carries_everything_the_panel_shows(client):
    village = client.get("/api/villages/1").json()["village"]
    assert village["village_name"] == "Sarle"
    assert village["risk_band"] == "CRITICAL"
    assert village["overall_rank"] == 1
    assert village["explanation_text"]
    assert village["hotspot_classification"] == "HOT_95"
    assert village["clusters"][0]["cluster_number"] == 1
    assert village["data_coverage_fraction"] == 1.0


def test_the_detail_names_its_indicators_from_the_configuration(client):
    village = client.get("/api/villages/1").json()["village"]
    labels = {indicator["indicator_code"]: indicator["label"] for indicator in village["indicators"]}
    assert labels["TB_CONFIRMED_RATE"] == "Confirmed TB rate"
    units = {i["indicator_code"]: i["unit"] for i in village["indicators"]}
    assert units["FACILITY_DISTANCE_KM"] == "km"


def test_an_unknown_village_is_not_found(client):
    assert client.get("/api/villages/999").status_code == 404


# --- the map --------------------------------------------------------------------------------------

def test_the_village_map_is_valid_geojson_with_what_the_map_colours_by(client):
    payload = client.get("/api/map/villages").json()
    assert payload["type"] == "FeatureCollection"
    assert len(payload["features"]) == 6
    properties = payload["features"][0]["properties"]
    for field_name in (
        "village_identifier", "village_name", "risk_band", "risk_score",
        "has_stale_data", "hotspot_classification",
    ):
        assert field_name in properties
    assert payload["features"][0]["geometry"]["type"] in ("Polygon", "MultiPolygon")


def test_the_village_map_holds_only_the_published_villages(client, repository):
    payload = client.get("/api/map/villages").json()
    identifiers = {f["properties"]["village_identifier"] for f in payload["features"]}
    assert identifiers == {row["village_identifier"] for row in repository.follow_up_rows()}


def test_the_boundary_map_separates_districts_from_blocks(client):
    payload = client.get("/api/map/boundaries").json()
    kinds = {feature["properties"]["boundary_kind"] for feature in payload["features"]}
    assert kinds == {"district", "block"}


def test_the_cluster_endpoint_gives_points_with_their_size(client):
    payload = client.get("/api/map/clusters").json()
    cluster = payload["clusters"][0]
    assert cluster["case_count"] == 35
    assert cluster["village_count"] == 2
    assert 84.0 < cluster["longitude"] < 87.0


# --- CSV export -------------------------------------------------------------------------------------

def read_csv_rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def test_the_csv_has_the_columns_the_specification_names(client):
    response = client.get("/api/followup-list.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = read_csv_rows(response.text)
    assert list(rows[0].keys()) == list(CSV_COLUMNS)


def test_the_csv_rows_are_exactly_the_filtered_list(client):
    """The file someone downloads must not disagree with the screen they downloaded it from."""
    parameters = {"district": "Khunti", "sort_by": "score", "sort_direction": "descending"}
    listed = client.get("/api/villages", params=parameters).json()["villages"]
    exported = read_csv_rows(client.get("/api/followup-list.csv", params=parameters).text)

    assert len(exported) == len(listed)
    assert [row["village"] for row in exported] == [v["village_name"] for v in listed]
    assert [row["score"] for row in exported] == [str(v["risk_score"]) for v in listed]


def test_the_csv_writes_flags_as_words_not_as_true_and_false(client):
    rows = read_csv_rows(client.get("/api/followup-list.csv").text)
    by_village = {row["village"]: row for row in rows}
    assert by_village["Sarle"]["hotspot"] == "yes"
    assert by_village["Sarle"]["in_cluster"] == "yes"
    assert by_village["Siram"]["stale"] == "yes"
    assert by_village["Torpa"]["stale"] == "no"


def test_the_csv_shows_coverage_as_a_percentage(client):
    rows = read_csv_rows(client.get("/api/followup-list.csv").text)
    by_village = {row["village"]: row for row in rows}
    assert by_village["Torpa"]["coverage_percentage"] == "80"
    assert by_village["Zedville"]["coverage_percentage"] == "35"


def test_an_unranked_village_has_an_empty_rank_rather_than_a_zero(client):
    rows = read_csv_rows(client.get("/api/followup-list.csv").text)
    by_village = {row["village"]: row for row in rows}
    assert by_village["Zedville"]["rank"] == ""


# --- configuration and operations -----------------------------------------------------------------------

def test_the_configuration_endpoint_reports_the_live_weights(client):
    payload = client.get("/api/configuration").json()
    codes = {indicator["indicator_code"] for indicator in payload["indicators"]}
    assert "TB_CONFIRMED_RATE" in codes
    assert sum(indicator["weight"] for indicator in payload["indicators"]) == 100
    assert payload["bands"]["CRITICAL"] == 75
    screening = next(
        i for i in payload["indicators"] if i["indicator_code"] == "TB_SCREENING_COVERAGE"
    )
    assert screening["higher_is_worse"] is False


def test_the_runs_endpoint_reports_history_and_open_quarantine(client):
    payload = client.get("/api/operations/runs").json()
    assert payload["runs"][0]["run_status"] == "PUBLISHED"
    assert payload["open_rejected_records"] == 1


def test_the_health_endpoint_answers_without_a_database(client):
    assert client.get("/healthz").json() == {"status": "ok"}
