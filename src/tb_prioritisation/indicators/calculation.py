"""Turning twelve months of reported measures into the six indicators that are scored.

Section 8.1 of the specification. Everything here works on dataframes and returns a dataframe, so
the whole calculation can be checked without a database.

The window for a reporting month is the twelve months ending at that month. A month counts as
having data only when every measure the indicator needs is present and not null for that month,
because an indicator built from a numerator with twelve months and a denominator with four would
be wrong in a way nothing downstream could detect.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas

from ..configuration import ScoringConfiguration


@dataclass(frozen=True)
class IndicatorRecipe:
    """How one indicator is built from the monthly measures."""

    code: str
    numerator_measure: str | None  # summed over the window
    denominator_kind: str  # population_thousands, population, window_sum or asha_latest
    denominator_measure: str | None = None
    multiply_by: float = 1.0

    @property
    def denominator_is_window_sum(self) -> bool:
        """True when the denominator covers the same months as the numerator.

        This decides whether a short window has to be scaled up: when both sides of the division
        come from the same months, a missing month removes it from both and the ratio is already
        right. Scaling the numerator alone would then inflate the result.
        """
        return self.denominator_kind == "window_sum"

    @property
    def required_measures(self) -> tuple[str, ...]:
        measures = []
        if self.numerator_measure:
            measures.append(self.numerator_measure)
        if self.denominator_measure:
            measures.append(self.denominator_measure)
        return tuple(measures)


INDICATOR_RECIPES = {
    "TB_CONFIRMED_RATE": IndicatorRecipe(
        "TB_CONFIRMED_RATE", "CONFIRMED_CASES", "population_thousands"
    ),
    "TB_SCREENING_COVERAGE": IndicatorRecipe(
        "TB_SCREENING_COVERAGE", "PEOPLE_SCREENED", "population", multiply_by=100.0
    ),
    "TB_PRESUMPTIVE_RATE": IndicatorRecipe(
        "TB_PRESUMPTIVE_RATE", "PRESUMPTIVE_CASES", "population_thousands"
    ),
    "TB_CONTACT_EXPOSURE": IndicatorRecipe(
        "TB_CONTACT_EXPOSURE", "SCREENED_CONTACTS", "window_sum",
        denominator_measure="PEOPLE_SCREENED", multiply_by=100.0,
    ),
    "ASHA_POPULATION_LOAD": IndicatorRecipe(
        "ASHA_POPULATION_LOAD", None, "asha_latest", denominator_measure="ASHA_WORKER_COUNT"
    ),
    "FACILITY_DISTANCE_KM": IndicatorRecipe("FACILITY_DISTANCE_KM", None, "none"),
}


def window_months(reporting_month: date, window_length: int) -> list[date]:
    """The months in the window, oldest first, ending at the reporting month."""
    months: list[date] = []
    year, month = reporting_month.year, reporting_month.month
    for _ in range(window_length):
        months.append(date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(months))


def last_day_of_month(month_start: date) -> date:
    next_month = (
        date(month_start.year + 1, 1, 1)
        if month_start.month == 12
        else date(month_start.year, month_start.month + 1, 1)
    )
    return next_month - timedelta(days=1)


def build_indicator_values(
    measure_frame: pandas.DataFrame,
    village_frame: pandas.DataFrame,
    reporting_month: date,
    configuration: ScoringConfiguration,
    facility_file_date: date | None = None,
) -> pandas.DataFrame:
    """Return one row per village and indicator for the given reporting month.

    `measure_frame` needs village_code, measure_code, reporting_month, measure_value, as_of_date.
    `village_frame` needs village_code, block_code, population and facility_distance_kilometres.
    """
    months = window_months(reporting_month, configuration.window_months)
    month_set = set(months)

    measures = measure_frame.copy()
    measures["reporting_month"] = pandas.to_datetime(measures["reporting_month"]).dt.date
    measures = measures[measures["reporting_month"].isin(month_set)]
    measures["as_of_date"] = pandas.to_datetime(measures["as_of_date"]).dt.date
    measures["measure_value"] = pandas.to_numeric(measures["measure_value"], errors="coerce")

    present = measures[measures["measure_value"].notna()]
    rows: list[dict] = []

    for village in village_frame.to_dict("records"):
        village_code = str(village["village_code"])
        village_measures = present[present["village_code"].astype(str) == village_code]
        for indicator_code in configuration.indicator_codes:
            rows.append(
                _build_one_indicator(
                    indicator_code,
                    village,
                    village_measures,
                    reporting_month,
                    configuration,
                    facility_file_date,
                )
            )

    indicator_frame = pandas.DataFrame(rows)
    return _add_block_reference_and_smoothing(indicator_frame, village_frame, configuration)


def _build_one_indicator(
    indicator_code: str,
    village: dict,
    village_measures: pandas.DataFrame,
    reporting_month: date,
    configuration: ScoringConfiguration,
    facility_file_date: date | None,
) -> dict:
    recipe = INDICATOR_RECIPES[indicator_code]
    village_code = str(village["village_code"])
    population = float(village["population"])

    base = {
        "reporting_month": reporting_month,
        "village_code": village_code,
        "indicator_code": indicator_code,
        "numerator": None,
        "denominator": None,
        "raw_value": None,
        "block_reference_value": None,
        "smoothed_value": None,
        "months_with_data": 0,
        "latest_as_of_date": None,
        "is_missing": True,
    }

    if indicator_code == "FACILITY_DISTANCE_KM":
        distance = village.get("facility_distance_kilometres")
        if distance is None or pandas.isna(distance):
            return base
        return {
            **base,
            "raw_value": float(distance),
            "months_with_data": configuration.window_months,
            "latest_as_of_date": facility_file_date,
            "is_missing": False,
        }

    months_with_every_measure = _months_with_every_measure(
        village_measures, recipe.required_measures
    )
    months_with_data = len(months_with_every_measure)
    base["months_with_data"] = months_with_data

    if months_with_data < configuration.minimum_months_with_data:
        return base

    usable = village_measures[village_measures["reporting_month"].isin(months_with_every_measure)]
    latest_as_of_date = usable["as_of_date"].max() if not usable.empty else None
    base["latest_as_of_date"] = latest_as_of_date

    numerator = _numerator_value(recipe, usable, population)
    denominator = _denominator_value(recipe, usable, population)

    if numerator is None or denominator is None or denominator == 0:
        return base

    # Scale a short window up to a full year, but only where the denominator does not also
    # shrink with the window. See IndicatorRecipe.denominator_is_window_sum.
    if (
        recipe.numerator_measure is not None
        and not recipe.denominator_is_window_sum
        and months_with_data < configuration.window_months
    ):
        numerator = numerator * configuration.window_months / months_with_data

    raw_value = numerator / denominator * recipe.multiply_by
    return {
        **base,
        "numerator": numerator,
        "denominator": denominator,
        "raw_value": raw_value,
        "is_missing": False,
    }


def _months_with_every_measure(
    village_measures: pandas.DataFrame, required_measures: tuple[str, ...]
) -> set:
    if not required_measures:
        return set()
    months_per_measure = [
        set(village_measures[village_measures["measure_code"] == measure_code]["reporting_month"])
        for measure_code in required_measures
    ]
    return set.intersection(*months_per_measure) if months_per_measure else set()


def _numerator_value(recipe: IndicatorRecipe, usable: pandas.DataFrame, population: float):
    if recipe.code == "ASHA_POPULATION_LOAD":
        return population
    if recipe.numerator_measure is None:
        return None
    return float(usable[usable["measure_code"] == recipe.numerator_measure]["measure_value"].sum())


def _denominator_value(recipe: IndicatorRecipe, usable: pandas.DataFrame, population: float):
    if recipe.denominator_kind == "population_thousands":
        return population / 1000.0
    if recipe.denominator_kind == "population":
        return population
    if recipe.denominator_kind == "window_sum":
        return float(
            usable[usable["measure_code"] == recipe.denominator_measure]["measure_value"].sum()
        )
    if recipe.denominator_kind == "asha_latest":
        asha_rows = usable[usable["measure_code"] == recipe.denominator_measure]
        if asha_rows.empty:
            return None
        latest_month = asha_rows["reporting_month"].max()
        return float(asha_rows[asha_rows["reporting_month"] == latest_month]["measure_value"].iloc[0])
    return None


def _add_block_reference_and_smoothing(
    indicator_frame: pandas.DataFrame,
    village_frame: pandas.DataFrame,
    configuration: ScoringConfiguration,
) -> pandas.DataFrame:
    """Attach each village's block level and the smoothed value. See section 8.2."""
    from .smoothing import add_smoothed_values

    block_for_village = {
        str(row["village_code"]): str(row["block_code"])
        for row in village_frame.to_dict("records")
    }
    indicator_frame = indicator_frame.copy()
    indicator_frame["block_code"] = indicator_frame["village_code"].map(block_for_village)
    return add_smoothed_values(indicator_frame, configuration)
