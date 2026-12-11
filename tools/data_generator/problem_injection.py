"""Putting problems into the generated data on purpose.

Clean data would never exercise the pipeline's validation, quarantine, staleness or
insufficient-data handling, so the generator introduces each of those conditions deliberately and
in a known quantity. Section 6.5 of the specification lists them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy
import pandas

from .configuration import GenerationConfiguration


@dataclass
class InjectedProblemSummary:
    """What was done to the data, so a run can be checked against what was intended."""

    missing_value_count: int = 0
    insufficient_village_codes: list[str] = field(default_factory=list)
    stale_village_codes: list[str] = field(default_factory=list)

    def describe(self) -> list[str]:
        return [
            f"{self.missing_value_count} measure values left empty",
            f"{len(self.insufficient_village_codes)} villages made insufficient-data: "
            + ", ".join(self.insufficient_village_codes),
            f"{len(self.stale_village_codes)} villages given out-of-date as_of_date values",
        ]


def _subtract_months(day: date, months: int) -> date:
    month_index = day.year * 12 + (day.month - 1) - months
    year, month = divmod(month_index, 12)
    # The 28th exists in every month, so stepping back never lands on an impossible date.
    return date(year, month + 1, min(day.day, 28))


def inject_problems(
    measure_frame: pandas.DataFrame,
    configuration: GenerationConfiguration,
    village_codes: list[str],
    months: list[date],
    random_generator: numpy.random.Generator,
) -> tuple[pandas.DataFrame, InjectedProblemSummary]:
    """Return the measures with problems added, and a record of what was added."""
    settings = configuration.problems
    frame = measure_frame.copy().reset_index(drop=True)
    summary = InjectedProblemSummary()

    # 1. Villages whose recent reporting stops, so they fall below the coverage floor.
    #    Chosen from the middle of the list by position, so the choice does not depend on risk.
    insufficient_codes = sorted(village_codes)[:: max(1, len(village_codes) // (settings.villages_made_insufficient + 1))]
    insufficient_codes = insufficient_codes[: settings.villages_made_insufficient]
    recent_months = set(months[-settings.insufficient_recent_months :])
    stops_reporting = (
        frame["village_code"].isin(insufficient_codes)
        & frame["reporting_month"].isin(recent_months)
        & frame["measure_code"].isin(["PEOPLE_SCREENED", "CONFIRMED_CASES"])
    )
    frame.loc[stops_reporting, "measure_value"] = numpy.nan
    summary.insufficient_village_codes = list(insufficient_codes)

    # 2. Scattered missing values across everything else.
    eligible_for_missing = ~stops_reporting & frame["measure_value"].notna()
    missing_draw = random_generator.random(len(frame)) < settings.missing_value_share
    becomes_missing = eligible_for_missing & missing_draw
    frame.loc[becomes_missing, "measure_value"] = numpy.nan
    summary.missing_value_count = int(becomes_missing.sum())

    # 3. Villages whose data was last updated long ago, so their indicators read as stale.
    stale_count = int(round(len(village_codes) * settings.stale_village_share))
    stale_codes = sorted(village_codes)[1 :: max(1, len(village_codes) // max(stale_count, 1))]
    stale_codes = [code for code in stale_codes if code not in set(insufficient_codes)][:stale_count]
    is_stale_village = frame["village_code"].isin(stale_codes)
    frame.loc[is_stale_village, "as_of_date"] = frame.loc[is_stale_village, "as_of_date"].map(
        lambda value: _subtract_months(value, settings.stale_age_months)
    )
    summary.stale_village_codes = list(stale_codes)

    return frame, summary


def build_bad_rows(
    measure_frame: pandas.DataFrame, month_start: date, village_codes: list[str]
) -> pandas.DataFrame:
    """Return rows that every row-level reject rule should catch, for one month's file.

    Covers a negative value, a village code that is not in the master, and a duplicate key.
    """
    good_rows = measure_frame[measure_frame["reporting_month"] == month_start]
    if good_rows.empty:
        return measure_frame

    first_village_code = village_codes[0]
    last_day = good_rows["as_of_date"].iloc[0]

    bad_rows = pandas.DataFrame(
        [
            {
                "village_code": first_village_code,
                "reporting_month": month_start,
                "measure_code": "PRESUMPTIVE_CASES",
                "measure_value": -5.0,
                "as_of_date": last_day,
            },
            {
                "village_code": "999999999",
                "reporting_month": month_start,
                "measure_code": "PEOPLE_SCREENED",
                "measure_value": 100.0,
                "as_of_date": last_day,
            },
            {
                "village_code": village_codes[1],
                "reporting_month": month_start,
                "measure_code": "ASHA_WORKER_COUNT",
                "measure_value": 3.0,
                "as_of_date": last_day,
            },
            {
                "village_code": village_codes[1],
                "reporting_month": month_start,
                "measure_code": "ASHA_WORKER_COUNT",
                "measure_value": 4.0,
                "as_of_date": last_day,
            },
        ]
    )
    return pandas.concat([good_rows, bad_rows], ignore_index=True)
