"""Turning indicators into a score, a band and a rank. Section 8.3.

Why a weighted sum of fixed reference ranges rather than a model: a village's score has to be
explainable to the person being asked to travel there, and it has to stay still when a village on
the other side of the district changes. Fixed ranges give both. The cost is that the weights are
a judgement rather than a fitted quantity, which is why they live in configuration and why the
weight sensitivity report exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas

from ..configuration import ScoringConfiguration
from ..indicators.calculation import last_day_of_month

INSUFFICIENT_DATA_BAND = "INSUFFICIENT_DATA"


@dataclass
class FactorDetail:
    """One indicator's part in one village's score."""

    indicator_code: str
    label: str
    unit: str
    raw_value: float | None
    smoothed_value: float | None
    risk_fraction: float | None
    weight: float
    contribution_points: float | None
    is_missing: bool
    is_stale: bool


@dataclass
class VillageScore:
    village_code: str
    reporting_month: date
    risk_score: float
    risk_band: str
    data_coverage_fraction: float
    has_stale_data: bool
    stale_indicator_codes: list[str]
    missing_indicator_codes: list[str]
    oldest_data_date: date | None
    factors: list[FactorDetail] = field(default_factory=list)
    overall_rank: int | None = None
    rank_within_district: int | None = None
    explanation_text: str = ""
    top_factors: list[dict] = field(default_factory=list)

    @property
    def is_insufficient(self) -> bool:
        return self.risk_band == INSUFFICIENT_DATA_BAND


def score_one_village(
    village_code: str,
    indicator_rows: pandas.DataFrame,
    reporting_month: date,
    configuration: ScoringConfiguration,
) -> VillageScore:
    """Score a single village from its indicator rows."""
    rows_by_indicator = {
        str(row["indicator_code"]): row for row in indicator_rows.to_dict("records")
    }
    month_end = last_day_of_month(reporting_month)

    factors: list[FactorDetail] = []
    stale_codes: list[str] = []
    missing_codes: list[str] = []
    oldest_data_date: date | None = None

    for indicator_code in configuration.indicator_codes:
        indicator = configuration.indicators[indicator_code]
        row = rows_by_indicator.get(indicator_code)
        is_missing = row is None or bool(row.get("is_missing", True))
        smoothed_value = None if is_missing else _as_float(row.get("smoothed_value"))
        if smoothed_value is None:
            is_missing = True

        is_stale = False
        if not is_missing:
            as_of_date = _as_date(row.get("latest_as_of_date"))
            if as_of_date is not None:
                age_in_days = (month_end - as_of_date).days
                is_stale = age_in_days > indicator.max_age_days
                if oldest_data_date is None or as_of_date < oldest_data_date:
                    oldest_data_date = as_of_date

        risk_fraction = None if is_missing else indicator.risk_fraction(smoothed_value)
        contribution = None if risk_fraction is None else indicator.weight * risk_fraction

        if is_missing:
            missing_codes.append(indicator_code)
        if is_stale:
            stale_codes.append(indicator_code)

        factors.append(
            FactorDetail(
                indicator_code=indicator_code,
                label=indicator.label,
                unit=indicator.unit,
                raw_value=None if row is None else _as_float(row.get("raw_value")),
                smoothed_value=smoothed_value,
                risk_fraction=risk_fraction,
                weight=indicator.weight,
                contribution_points=contribution,
                is_missing=is_missing,
                is_stale=is_stale,
            )
        )

    present_factors = [factor for factor in factors if not factor.is_missing]
    present_weight = sum(factor.weight for factor in present_factors)
    coverage = present_weight / configuration.total_weight if configuration.total_weight else 0.0

    if present_weight > 0:
        total_points = sum(factor.contribution_points or 0.0 for factor in present_factors)
        score = round(100.0 * total_points / present_weight, 2)
    else:
        score = 0.0

    band = (
        INSUFFICIENT_DATA_BAND
        if coverage < configuration.minimum_coverage
        else configuration.band_for_score(score)
    )

    village_score = VillageScore(
        village_code=village_code,
        reporting_month=reporting_month,
        risk_score=score,
        risk_band=band,
        data_coverage_fraction=round(coverage, 3),
        has_stale_data=bool(stale_codes),
        stale_indicator_codes=stale_codes,
        missing_indicator_codes=missing_codes,
        oldest_data_date=oldest_data_date,
        factors=factors,
    )
    # The explanation and the stored top factors come from these same rows, so the number, the
    # list and the sentence can never disagree with one another.
    from .explanation import build_explanation

    village_score.explanation_text = build_explanation(village_score, configuration)
    village_score.top_factors = _top_factors(village_score, configuration)
    return village_score


def score_all_villages(
    indicator_frame: pandas.DataFrame,
    village_frame: pandas.DataFrame,
    reporting_month: date,
    configuration: ScoringConfiguration,
) -> list[VillageScore]:
    """Score every village, then rank the ones with enough data. See section 8.3 steps 5 to 7."""
    scores: list[VillageScore] = []
    for village in village_frame.to_dict("records"):
        village_code = str(village["village_code"])
        village_rows = indicator_frame[indicator_frame["village_code"].astype(str) == village_code]
        scores.append(
            score_one_village(village_code, village_rows, reporting_month, configuration)
        )

    _apply_ranks(scores, village_frame)
    return scores


def _top_factors(
    score: VillageScore, configuration: ScoringConfiguration, maximum: int = 3
) -> list[dict]:
    """The indicators that contributed most, largest first, ignoring those contributing nothing."""
    from .explanation import level_word_for

    contributing = [
        factor
        for factor in score.factors
        if not factor.is_missing and (factor.contribution_points or 0.0) > 0
    ]
    configuration_order = {
        code: position for position, code in enumerate(configuration.indicator_codes)
    }
    contributing.sort(
        key=lambda factor: (
            -(factor.contribution_points or 0.0),
            configuration_order.get(factor.indicator_code, 99),
        )
    )
    return [
        {
            "code": factor.indicator_code,
            "label": factor.label,
            "value": factor.smoothed_value,
            "unit": factor.unit,
            "level": level_word_for(factor, configuration),
        }
        for factor in contributing[:maximum]
    ]


def _apply_ranks(scores: list[VillageScore], village_frame: pandas.DataFrame) -> None:
    """Rank by score, then coverage, then population, then code, so ties never shuffle."""
    population_for_village = {
        str(row["village_code"]): float(row["population"])
        for row in village_frame.to_dict("records")
    }
    district_for_village = {
        str(row["village_code"]): str(row.get("district_name", ""))
        for row in village_frame.to_dict("records")
    }

    rankable = [score for score in scores if not score.is_insufficient]
    rankable.sort(
        key=lambda score: (
            -score.risk_score,
            -score.data_coverage_fraction,
            -population_for_village.get(score.village_code, 0.0),
            score.village_code,
        )
    )
    for position, score in enumerate(rankable, start=1):
        score.overall_rank = position

    by_district: dict[str, list[VillageScore]] = {}
    for score in rankable:
        by_district.setdefault(district_for_village.get(score.village_code, ""), []).append(score)
    for district_scores in by_district.values():
        for position, score in enumerate(district_scores, start=1):
            score.rank_within_district = position


def _as_float(value) -> float | None:
    if value is None or (isinstance(value, float) and pandas.isna(value)):
        return None
    try:
        if pandas.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return float(value)


def _as_date(value) -> date | None:
    if value is None:
        return None
    try:
        if pandas.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, date):
        return value
    return pandas.to_datetime(value).date()
