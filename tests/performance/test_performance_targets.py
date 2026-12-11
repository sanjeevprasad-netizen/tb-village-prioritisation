"""The performance targets in section 13.1.

These run against two hundred villages, the size of the real study area. They are deliberately
measured end to end rather than per function: what matters is whether a health worker on a phone
waits, not whether one routine is quick.
"""

from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path

import pandas
import pytest
from fastapi.testclient import TestClient

from tb_prioritisation.api.follow_up_list import VillageFilters, apply_filters, build_csv
from tb_prioritisation.api.main import application, get_repository
from tb_prioritisation.configuration import load_scoring_configuration
from tb_prioritisation.scoring.risk_score import score_all_villages

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VILLAGE_COUNT = 200
REPORTING_MONTH = date(2026, 11, 1)

SCORING_SECONDS_LIMIT = 3.0
ENDPOINT_SECONDS_LIMIT = 1.0
MAP_BYTES_LIMIT = 1_000_000


@pytest.fixture(scope="module")
def scoring_configuration():
    return load_scoring_configuration(PROJECT_ROOT)


def build_indicator_frame(configuration) -> tuple[pandas.DataFrame, pandas.DataFrame]:
    import numpy

    random_generator = numpy.random.default_rng(3)
    village_rows = []
    indicator_rows = []
    for position in range(VILLAGE_COUNT):
        village_code = f"{600000 + position}"
        village_rows.append(
            {
                "village_code": village_code,
                "population": int(random_generator.integers(100, 7000)),
                "district_name": "Ranchi" if position < VILLAGE_COUNT // 2 else "Khunti",
            }
        )
        for indicator_code in configuration.indicator_codes:
            indicator = configuration.indicators[indicator_code]
            lowest, highest = sorted((indicator.zero_risk_at, indicator.full_risk_at))
            value = float(random_generator.uniform(lowest, highest))
            indicator_rows.append(
                {
                    "village_code": village_code,
                    "indicator_code": indicator_code,
                    "raw_value": value,
                    "smoothed_value": value,
                    "latest_as_of_date": date(2026, 11, 30),
                    "is_missing": False,
                }
            )
    return pandas.DataFrame(indicator_rows), pandas.DataFrame(village_rows)


def test_scoring_two_hundred_villages_is_well_under_three_seconds(scoring_configuration):
    indicator_frame, village_frame = build_indicator_frame(scoring_configuration)

    started_at = time.monotonic()
    scores = score_all_villages(
        indicator_frame, village_frame, REPORTING_MONTH, scoring_configuration
    )
    elapsed_seconds = time.monotonic() - started_at

    assert len(scores) == VILLAGE_COUNT
    assert elapsed_seconds < SCORING_SECONDS_LIMIT, f"scoring took {elapsed_seconds:.2f} s"


def build_large_repository():
    from tests.api.conftest import PUBLISHED_RUN, InMemoryRepository, follow_up_row

    bands = ["LOW", "MODERATE", "HIGH", "CRITICAL"]
    rows = [
        follow_up_row(
            village_identifier=position + 1,
            village_code=f"{600000 + position}",
            village_name=f"Village {position:03d}",
            block_name=f"Block {position % 18}",
            district_name="Ranchi" if position < VILLAGE_COUNT // 2 else "Khunti",
            population=100 + position * 7,
            risk_score=round(100.0 * (VILLAGE_COUNT - position) / VILLAGE_COUNT, 2),
            risk_band=bands[position % len(bands)],
            overall_rank=position + 1,
            rank_within_district=(position % (VILLAGE_COUNT // 2)) + 1,
        )
        for position in range(VILLAGE_COUNT)
    ]
    return InMemoryRepository(rows=rows, published=PUBLISHED_RUN)


@pytest.fixture(scope="module")
def large_client():
    repository = build_large_repository()
    application.dependency_overrides[get_repository] = lambda: repository
    with TestClient(application) as test_client:
        yield test_client
    application.dependency_overrides.clear()


def test_the_village_list_answers_in_under_a_second(large_client):
    started_at = time.monotonic()
    response = large_client.get("/api/villages")
    elapsed_seconds = time.monotonic() - started_at

    assert response.status_code == 200
    assert response.json()["village_count"] == VILLAGE_COUNT
    assert elapsed_seconds < ENDPOINT_SECONDS_LIMIT, f"took {elapsed_seconds:.2f} s"


def test_the_filtered_village_list_answers_in_under_a_second(large_client):
    started_at = time.monotonic()
    response = large_client.get(
        "/api/villages",
        params={"district": "Ranchi", "minimum_score": 20, "sort_by": "score",
                "sort_direction": "descending"},
    )
    elapsed_seconds = time.monotonic() - started_at

    assert response.status_code == 200
    assert elapsed_seconds < ENDPOINT_SECONDS_LIMIT, f"took {elapsed_seconds:.2f} s"


def test_the_village_map_answers_in_under_a_second(large_client):
    started_at = time.monotonic()
    response = large_client.get("/api/map/villages")
    elapsed_seconds = time.monotonic() - started_at

    assert response.status_code == 200
    assert elapsed_seconds < ENDPOINT_SECONDS_LIMIT, f"took {elapsed_seconds:.2f} s"


def test_the_csv_export_answers_in_under_a_second(large_client):
    started_at = time.monotonic()
    response = large_client.get("/api/followup-list.csv")
    elapsed_seconds = time.monotonic() - started_at

    assert response.status_code == 200
    assert elapsed_seconds < ENDPOINT_SECONDS_LIMIT, f"took {elapsed_seconds:.2f} s"


def test_filtering_and_exporting_two_hundred_villages_is_immediate():
    """The list and the CSV share this code, so it runs twice for every screen that exports."""
    from tests.api.conftest import follow_up_row

    rows = [
        follow_up_row(village_identifier=position, village_code=f"{600000 + position}",
                      village_name=f"Village {position:03d}")
        for position in range(VILLAGE_COUNT)
    ]
    started_at = time.monotonic()
    for _ in range(20):
        filtered = apply_filters(rows, VillageFilters(sort_by="score"))
        build_csv(filtered)
    elapsed_seconds = time.monotonic() - started_at
    assert elapsed_seconds < ENDPOINT_SECONDS_LIMIT, f"20 rounds took {elapsed_seconds:.2f} s"


def test_the_simplified_village_map_fits_in_a_megabyte():
    """Checked against the real boundaries when they are present, since shape detail is the cost.

    The tolerance that produces this is far below what is visible at the zoom levels the map
    allows, so the saving costs the reader nothing.
    """
    import geopandas

    from tb_prioritisation.api.repository import MAP_SIMPLIFY_TOLERANCE_DEGREES

    boundary_path = (
        PROJECT_ROOT / "data" / "source_drops" / "village_master" / "village_boundaries.geojson"
    )
    if not boundary_path.exists():
        pytest.skip("Phase 1 has not been run here, so there are no real boundaries to measure")

    boundary_frame = geopandas.read_file(boundary_path)
    simplified = boundary_frame.copy()
    simplified["geometry"] = boundary_frame.geometry.simplify(
        MAP_SIMPLIFY_TOLERANCE_DEGREES, preserve_topology=True
    )

    payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": json.loads(geopandas.GeoSeries([geometry]).to_json())["features"][0][
                    "geometry"
                ],
                "properties": {"village_code": str(code)},
            }
            for geometry, code in zip(simplified.geometry, simplified["village_code"])
        ],
    }
    size_in_bytes = len(json.dumps(payload).encode("utf-8"))
    assert size_in_bytes < MAP_BYTES_LIMIT, f"map GeoJSON was {size_in_bytes / 1000:.0f} kB"
