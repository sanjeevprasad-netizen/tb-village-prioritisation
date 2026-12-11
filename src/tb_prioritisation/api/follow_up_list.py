"""Filtering and sorting the follow-up list, and writing it out as CSV.

The whole published list is two hundred rows, so it is fetched once and filtered in Python rather
than rebuilt as SQL for each combination of filters. That is fast enough by a wide margin, and it
buys something that matters more: the list endpoint and the CSV export run the same code over the
same rows, so the file a health worker downloads cannot disagree with the screen they downloaded
it from.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

HOT_CLASSIFICATIONS = frozenset({"HOT_90", "HOT_95", "HOT_99"})
INSUFFICIENT_DATA_BAND = "INSUFFICIENT_DATA"

# Only these may be sorted on. A name that is not here is refused rather than passed through.
SORTABLE_FIELDS = {
    "rank": "overall_rank",
    "score": "risk_score",
    "village": "village_name",
    "block": "block_name",
    "district": "district_name",
    "population": "population",
    "coverage": "data_coverage_fraction",
}

CSV_COLUMNS = (
    "rank", "village", "block", "district", "score", "band", "main_factor", "explanation",
    "coverage_percentage", "stale", "hotspot", "in_cluster", "data_as_of",
)


@dataclass
class VillageFilters:
    district: str | None = None
    block: str | None = None
    bands: list[str] = field(default_factory=list)
    minimum_score: float | None = None
    stale_only: bool = False
    hotspot_only: bool = False
    insufficient_data_only: bool = False
    search: str | None = None
    sort_by: str = "rank"
    sort_direction: str = "ascending"

    def validated_sort_field(self) -> str:
        if self.sort_by not in SORTABLE_FIELDS:
            raise ValueError(
                f"'{self.sort_by}' cannot be sorted on. Use one of: {', '.join(SORTABLE_FIELDS)}."
            )
        return SORTABLE_FIELDS[self.sort_by]

    @property
    def sort_descending(self) -> bool:
        return self.sort_direction.lower().startswith("desc")


def row_matches(row: dict, filters: VillageFilters) -> bool:
    """Whether one follow-up row survives the filters."""
    if filters.district and str(row.get("district_name", "")) != filters.district:
        return False
    if filters.block and str(row.get("block_name", "")) != filters.block:
        return False
    if filters.bands and str(row.get("risk_band", "")) not in filters.bands:
        return False
    if filters.minimum_score is not None and float(row.get("risk_score") or 0) < filters.minimum_score:
        return False
    if filters.stale_only and not row.get("has_stale_data"):
        return False
    if filters.hotspot_only and str(row.get("hotspot_classification", "")) not in HOT_CLASSIFICATIONS:
        return False
    if filters.insufficient_data_only and str(row.get("risk_band")) != INSUFFICIENT_DATA_BAND:
        return False
    if filters.search:
        wanted = filters.search.strip().lower()
        searchable = " ".join(
            str(row.get(field_name, ""))
            for field_name in ("village_name", "village_code", "block_name", "district_name")
        ).lower()
        if wanted not in searchable:
            return False
    return True


def sort_key_for(row: dict, sort_field: str):
    """Sort villages so that the ones with no rank always sit at the end.

    A village with too little data has no rank. It must not be allowed to float to the top of a
    list of places to visit, and it must not disappear either, so it is pushed to the end in both
    sort directions and ordered by name among its own kind.
    """
    value = row.get(sort_field)
    is_missing = value is None
    if sort_field == "overall_rank":
        return (is_missing, value if value is not None else 0, str(row.get("village_name", "")))
    if isinstance(value, str):
        return (is_missing, value.lower(), str(row.get("village_name", "")))
    return (is_missing, float(value) if value is not None else 0.0, str(row.get("village_name", "")))


def apply_filters(rows: list[dict], filters: VillageFilters) -> list[dict]:
    """Return the rows that match, in the order asked for."""
    sort_field = filters.validated_sort_field()
    matching = [row for row in rows if row_matches(row, filters)]

    unranked = [row for row in matching if row.get("overall_rank") is None]
    ranked = [row for row in matching if row.get("overall_rank") is not None]

    ranked.sort(key=lambda row: sort_key_for(row, sort_field), reverse=filters.sort_descending)
    unranked.sort(key=lambda row: str(row.get("village_name", "")).lower())
    return ranked + unranked


def main_factor_label(row: dict) -> str:
    top_factors = row.get("top_factors") or []
    if not top_factors:
        return ""
    return str(top_factors[0].get("label", ""))


def build_csv(rows: list[dict]) -> str:
    """Write the follow-up list as CSV, one row per village, in the order given."""
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow(
            [
                row.get("overall_rank") if row.get("overall_rank") is not None else "",
                row.get("village_name", ""),
                row.get("block_name", ""),
                row.get("district_name", ""),
                row.get("risk_score", ""),
                row.get("risk_band", ""),
                main_factor_label(row),
                row.get("explanation_text", ""),
                round(float(row.get("data_coverage_fraction") or 0) * 100),
                "yes" if row.get("has_stale_data") else "no",
                "yes" if str(row.get("hotspot_classification", "")) in HOT_CLASSIFICATIONS else "no",
                "yes" if row.get("is_in_case_cluster") else "no",
                row.get("oldest_data_date") or "",
            ]
        )
    return output.getvalue()
