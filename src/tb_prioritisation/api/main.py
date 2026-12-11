"""The FastAPI application. Section 11.

Every data endpoint reports which run it answered from, because a map that does not say how old
it is invites someone to act on last month's picture without knowing.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from ..configuration import load_scoring_configuration
from ..database import open_connection
from .follow_up_list import (
    HOT_CLASSIFICATIONS,
    INSUFFICIENT_DATA_BAND,
    VillageFilters,
    apply_filters,
    build_csv,
)
from .repository import DatabaseRepository, Repository

PROJECT_ROOT = Path(os.environ.get("TB_PROJECT_ROOT", "."))
WEB_FOLDER = PROJECT_ROOT / "web"

application = FastAPI(
    title="TB village prioritisation",
    description=(
        "Village-level TB follow-up priorities for Ranchi and Khunti. "
        "All TB measures and case locations are synthetic."
    ),
    version="0.1.0",
)
# The map GeoJSON compresses to a fraction of its size, which is what makes it usable on a phone.
application.add_middleware(GZipMiddleware, minimum_size=1000)


def get_repository():
    """Open a connection per request. Overridden in tests with an in-memory repository."""
    with open_connection() as connection:
        yield DatabaseRepository(connection)


def _published_run_or_fail(repository: Repository):
    published = repository.published_run()
    if published is None:
        raise HTTPException(
            status_code=503,
            detail="No run has been published yet, so there is nothing to show.",
        )
    return published


def _run_details(published) -> dict:
    return {
        "pipeline_run_identifier": published.pipeline_run_identifier,
        "reporting_month": published.reporting_month.isoformat()
        if hasattr(published.reporting_month, "isoformat")
        else str(published.reporting_month),
        "published_at": published.published_at.isoformat()
        if hasattr(published.published_at, "isoformat")
        else str(published.published_at),
    }


def _filters_from_query(
    district: str | None,
    block: str | None,
    band: list[str] | None,
    minimum_score: float | None,
    stale_only: bool,
    hotspot_only: bool,
    insufficient_data_only: bool,
    search: str | None,
    sort_by: str,
    sort_direction: str,
) -> VillageFilters:
    filters = VillageFilters(
        district=district,
        block=block,
        bands=list(band or []),
        minimum_score=minimum_score,
        stale_only=stale_only,
        hotspot_only=hotspot_only,
        insufficient_data_only=insufficient_data_only,
        search=search,
        sort_by=sort_by,
        sort_direction=sort_direction,
    )
    try:
        filters.validated_sort_field()
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return filters


# --- endpoints -----------------------------------------------------------------------------------

@application.get("/api/summary")
def read_summary(repository: Repository = Depends(get_repository)) -> dict:
    published = _published_run_or_fail(repository)
    rows = repository.follow_up_rows()

    band_counts: dict[str, int] = {}
    for row in rows:
        band_counts[row["risk_band"]] = band_counts.get(row["risk_band"], 0) + 1

    pipeline_configuration = yaml.safe_load(
        (PROJECT_ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8")
    )

    return {
        **_run_details(published),
        "village_count": len(rows),
        "band_counts": band_counts,
        "stale_village_count": sum(1 for row in rows if row["has_stale_data"]),
        "insufficient_data_village_count": sum(
            1 for row in rows if row["risk_band"] == INSUFFICIENT_DATA_BAND
        ),
        "hotspot_village_count": sum(
            1 for row in rows if row["hotspot_classification"] in HOT_CLASSIFICATIONS
        ),
        "districts": repository.districts_with_blocks(),
        "map_extent": repository.map_extent(),
        "tile_url": pipeline_configuration["map"]["tile_url"],
        "tile_attribution": pipeline_configuration["map"]["tile_attribution"],
    }


@application.get("/api/villages")
def read_villages(
    district: str | None = None,
    block: str | None = None,
    band: list[str] | None = Query(default=None),
    minimum_score: float | None = None,
    stale_only: bool = False,
    hotspot_only: bool = False,
    insufficient_data_only: bool = False,
    search: str | None = None,
    sort_by: str = "rank",
    sort_direction: str = "ascending",
    repository: Repository = Depends(get_repository),
) -> dict:
    published = _published_run_or_fail(repository)
    filters = _filters_from_query(
        district, block, band, minimum_score, stale_only, hotspot_only,
        insufficient_data_only, search, sort_by, sort_direction,
    )
    rows = apply_filters(repository.follow_up_rows(), filters)
    return {**_run_details(published), "village_count": len(rows), "villages": rows}


@application.get("/api/villages/{village_identifier}")
def read_village_detail(
    village_identifier: int, repository: Repository = Depends(get_repository)
) -> dict:
    published = _published_run_or_fail(repository)
    detail = repository.village_detail(village_identifier)
    if detail is None:
        raise HTTPException(status_code=404, detail="No such village in the published run.")

    configuration = load_scoring_configuration(PROJECT_ROOT)
    for indicator in detail.get("indicators", []):
        definition = configuration.indicators.get(indicator["indicator_code"])
        if definition is not None:
            indicator["label"] = definition.label
            indicator["unit"] = definition.unit
    return {**_run_details(published), "village": detail}


@application.get("/api/map/villages")
def read_map_villages(repository: Repository = Depends(get_repository)) -> dict:
    _published_run_or_fail(repository)
    return repository.village_geojson()


@application.get("/api/map/boundaries")
def read_map_boundaries(repository: Repository = Depends(get_repository)) -> dict:
    return repository.boundary_geojson()


@application.get("/api/map/clusters")
def read_map_clusters(repository: Repository = Depends(get_repository)) -> dict:
    published = _published_run_or_fail(repository)
    return {**_run_details(published), "clusters": repository.cluster_points()}


@application.get("/api/followup-list.csv")
def read_follow_up_csv(
    district: str | None = None,
    block: str | None = None,
    band: list[str] | None = Query(default=None),
    minimum_score: float | None = None,
    stale_only: bool = False,
    hotspot_only: bool = False,
    insufficient_data_only: bool = False,
    search: str | None = None,
    sort_by: str = "rank",
    sort_direction: str = "ascending",
    repository: Repository = Depends(get_repository),
) -> Response:
    published = _published_run_or_fail(repository)
    filters = _filters_from_query(
        district, block, band, minimum_score, stale_only, hotspot_only,
        insufficient_data_only, search, sort_by, sort_direction,
    )
    rows = apply_filters(repository.follow_up_rows(), filters)
    file_name = f"tb_followup_{published.reporting_month}.csv"
    return PlainTextResponse(
        build_csv(rows),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@application.get("/api/configuration")
def read_configuration() -> dict:
    configuration = load_scoring_configuration(PROJECT_ROOT)
    return {
        "indicators": [
            {
                "indicator_code": indicator.code,
                "label": indicator.label,
                "unit": indicator.unit,
                "weight": indicator.weight,
                "zero_risk_at": indicator.zero_risk_at,
                "full_risk_at": indicator.full_risk_at,
                "higher_is_worse": indicator.higher_is_worse,
            }
            for indicator in configuration.indicators.values()
        ],
        "bands": configuration.bands,
        "minimum_coverage": configuration.minimum_coverage,
    }


@application.get("/api/operations/runs")
def read_runs(repository: Repository = Depends(get_repository)) -> dict:
    return {
        "runs": repository.recent_runs(20),
        **repository.open_quarantine_counts(),
    }


@application.get("/healthz", include_in_schema=False)
def read_health() -> dict:
    return {"status": "ok"}


# The web application is served from the same origin as the API, so the page needs no cross-origin
# configuration and no separate server.
if WEB_FOLDER.is_dir():
    application.mount("/", StaticFiles(directory=str(WEB_FOLDER), html=True), name="web")
else:
    @application.get("/", include_in_schema=False)
    def read_root() -> dict:
        return {"message": "The web folder is not present; the API is running."}
