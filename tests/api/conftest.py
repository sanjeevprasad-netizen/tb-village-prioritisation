"""A repository that holds rows in memory, so the API can be tested without a database."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from tb_prioritisation.api.main import application, get_repository
from tb_prioritisation.api.repository import PublishedRun

PUBLISHED_RUN = PublishedRun(
    pipeline_run_identifier=7,
    reporting_month=date(2026, 11, 1),
    published_at=datetime(2026, 12, 11, 9, 30, 0),
)


def follow_up_row(**overrides) -> dict:
    row = {
        "village_identifier": 1,
        "village_code": "373367",
        "village_name": "Sarle",
        "block_name": "Burmu",
        "district_name": "Ranchi",
        "population": 2011,
        "risk_score": 80.0,
        "risk_band": "CRITICAL",
        "overall_rank": 1,
        "rank_within_district": 1,
        "data_coverage_fraction": 1.0,
        "has_stale_data": False,
        "stale_indicator_codes": [],
        "missing_indicator_codes": [],
        "top_factors": [
            {"code": "TB_CONFIRMED_RATE", "label": "Confirmed TB rate", "value": 3.4,
             "unit": "per 1,000 per year", "level": "very high"}
        ],
        "explanation_text": "Confirmed TB rate (3.4 per 1,000 per year) is very high.",
        "oldest_data_date": "2026-11-30",
        "hotspot_classification": "HOT_95",
        "is_in_case_cluster": True,
    }
    row.update(overrides)
    return row


def build_rows() -> list[dict]:
    """Six villages chosen so that every filter has something to include and something to drop."""
    return [
        follow_up_row(),
        follow_up_row(
            village_identifier=2, village_code="373368", village_name="Siram",
            block_name="Burmu", district_name="Ranchi", population=846,
            risk_score=60.0, risk_band="HIGH", overall_rank=2, rank_within_district=2,
            hotspot_classification="NOT_SIGNIFICANT", is_in_case_cluster=False,
            has_stale_data=True, stale_indicator_codes=["TB_CONFIRMED_RATE"],
        ),
        follow_up_row(
            village_identifier=3, village_code="374001", village_name="Murhu",
            block_name="Murhu", district_name="Khunti", population=1500,
            risk_score=45.0, risk_band="MODERATE", overall_rank=3, rank_within_district=1,
            hotspot_classification="HOT_90", is_in_case_cluster=False,
        ),
        follow_up_row(
            village_identifier=4, village_code="374002", village_name="Torpa",
            block_name="Torpa", district_name="Khunti", population=900,
            risk_score=20.0, risk_band="LOW", overall_rank=4, rank_within_district=2,
            hotspot_classification="NOT_SIGNIFICANT", is_in_case_cluster=False,
            data_coverage_fraction=0.8,
        ),
        follow_up_row(
            village_identifier=5, village_code="374003", village_name="Aaronpur",
            block_name="Torpa", district_name="Khunti", population=300,
            risk_score=15.0, risk_band="LOW", overall_rank=5, rank_within_district=3,
            hotspot_classification="NOT_SIGNIFICANT", is_in_case_cluster=False,
        ),
        follow_up_row(
            village_identifier=6, village_code="374004", village_name="Zedville",
            block_name="Murhu", district_name="Khunti", population=120,
            risk_score=30.0, risk_band="INSUFFICIENT_DATA", overall_rank=None,
            rank_within_district=None, data_coverage_fraction=0.35,
            missing_indicator_codes=["TB_CONFIRMED_RATE", "TB_SCREENING_COVERAGE"],
            hotspot_classification="NOT_SIGNIFICANT", is_in_case_cluster=False,
            explanation_text="Too little data to rank this village.",
            top_factors=[],
        ),
    ]


class InMemoryRepository:
    def __init__(self, rows: list[dict] | None = None, published: PublishedRun | None = PUBLISHED_RUN):
        self._rows = rows if rows is not None else build_rows()
        self._published = published

    def published_run(self):
        return self._published

    def follow_up_rows(self) -> list[dict]:
        return [dict(row) for row in self._rows]

    def village_detail(self, village_identifier: int):
        for row in self._rows:
            if row["village_identifier"] == village_identifier:
                detail = dict(row)
                detail["indicators"] = [
                    {"indicator_code": "TB_CONFIRMED_RATE", "raw_value": 3.4,
                     "smoothed_value": 3.4, "risk_fraction": 0.83, "weight": 30.0,
                     "contribution_points": 24.9, "is_missing": False, "is_stale": False},
                    {"indicator_code": "FACILITY_DISTANCE_KM", "raw_value": 8.2,
                     "smoothed_value": 8.2, "risk_fraction": 0.78, "weight": 10.0,
                     "contribution_points": 7.8, "is_missing": False, "is_stale": False},
                ]
                detail["clusters"] = (
                    [{"cluster_number": 1, "case_count_in_village": 12, "case_count_in_cluster": 35}]
                    if row["is_in_case_cluster"]
                    else []
                )
                return detail
        return None

    def districts_with_blocks(self):
        return [
            {"district_name": "Khunti", "blocks": ["Murhu", "Torpa"]},
            {"district_name": "Ranchi", "blocks": ["Burmu"]},
        ]

    def map_extent(self):
        return [85.0, 23.0, 85.8, 23.4]

    def village_geojson(self):
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "MultiPolygon",
                        "coordinates": [[[[85.0, 23.0], [85.1, 23.0], [85.1, 23.1], [85.0, 23.0]]]],
                    },
                    "properties": {
                        "village_identifier": row["village_identifier"],
                        "village_code": row["village_code"],
                        "village_name": row["village_name"],
                        "risk_band": row["risk_band"],
                        "risk_score": row["risk_score"],
                        "has_stale_data": row["has_stale_data"],
                        "hotspot_classification": row["hotspot_classification"],
                    },
                }
                for row in self._rows
            ],
        }

    def boundary_geojson(self):
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "MultiPolygon",
                        "coordinates": [[[[85.0, 23.0], [85.8, 23.0], [85.8, 23.4], [85.0, 23.0]]]],
                    },
                    "properties": {"boundary_kind": "district", "name": "Ranchi"},
                },
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "MultiPolygon",
                        "coordinates": [[[[85.0, 23.0], [85.4, 23.0], [85.4, 23.2], [85.0, 23.0]]]],
                    },
                    "properties": {"boundary_kind": "block", "name": "Burmu",
                                   "district_name": "Ranchi"},
                },
            ],
        }

    def cluster_points(self):
        return [
            {"cluster_number": 1, "case_count": 35, "village_count": 2,
             "longitude": 85.2, "latitude": 23.1,
             "earliest_notified_date": "2026-06-02", "latest_notified_date": "2026-10-28"},
        ]

    def recent_runs(self, limit: int = 20):
        return [
            {"pipeline_run_identifier": 7, "load_mode": "full", "reporting_month": "2026-11-01",
             "run_status": "PUBLISHED", "started_at": "2026-12-11T09:29:00",
             "finished_at": "2026-12-11T09:30:00", "villages_scored_count": 6,
             "failure_message": None, "failed_check_count": 0, "total_duration_seconds": 1.2},
        ][:limit]

    def open_quarantine_counts(self):
        return {"open_rejected_files": 0, "open_rejected_records": 1}


@pytest.fixture
def repository() -> InMemoryRepository:
    return InMemoryRepository()


@pytest.fixture
def client(repository):
    application.dependency_overrides[get_repository] = lambda: repository
    with TestClient(application) as test_client:
        yield test_client
    application.dependency_overrides.clear()


@pytest.fixture
def client_without_published_run():
    application.dependency_overrides[get_repository] = lambda: InMemoryRepository(published=None)
    with TestClient(application) as test_client:
        yield test_client
    application.dependency_overrides.clear()
