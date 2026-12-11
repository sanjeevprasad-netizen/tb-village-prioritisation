"""Pulling small villages towards their block's level, so noise is not read as signal.

Section 8.2. A village of sixty people with one case shows 16.7 per 1,000, which says far more
about the village being small than about its TB burden. Smoothing treats the block's level as a
prior worth a fixed number of people: for a village of sixty that prior dominates, while for a
village of three thousand it barely moves the number at all.
"""

from __future__ import annotations

import pandas

from ..configuration import ScoringConfiguration


def block_reference_values(
    indicator_frame: pandas.DataFrame, indicator_code: str
) -> dict[str, float]:
    """Return each block's own level for one indicator: its total over its total.

    Villages with no data for the indicator are left out, because a village that reported nothing
    should not pull its block's level towards zero.
    """
    usable = indicator_frame[
        (indicator_frame["indicator_code"] == indicator_code)
        & (~indicator_frame["is_missing"])
        & indicator_frame["numerator"].notna()
        & indicator_frame["denominator"].notna()
    ]
    if usable.empty:
        return {}

    totals = usable.groupby("block_code").agg(
        total_numerator=("numerator", "sum"), total_denominator=("denominator", "sum")
    )
    return {
        str(block_code): float(row.total_numerator) / float(row.total_denominator)
        for block_code, row in totals.iterrows()
        if float(row.total_denominator) != 0
    }


def smooth_rate(
    numerator: float, denominator_in_thousands: float, block_rate: float, prior_strength: float
) -> float:
    """A rate per thousand, pulled towards the block rate by `prior_strength` thousand people."""
    return (numerator + prior_strength * block_rate) / (denominator_in_thousands + prior_strength)


def smooth_proportion(
    numerator: float, denominator_people: float, block_proportion: float, prior_strength: float
) -> float:
    """A percentage, pulled towards the block proportion by `prior_strength` people.

    `block_proportion` is a fraction between 0 and 1; the result is a percentage.
    """
    return (
        100.0
        * (numerator + prior_strength * block_proportion)
        / (denominator_people + prior_strength)
    )


def add_smoothed_values(
    indicator_frame: pandas.DataFrame, configuration: ScoringConfiguration
) -> pandas.DataFrame:
    """Fill in block_reference_value and smoothed_value for every row."""
    frame = indicator_frame.copy()
    block_reference_column: list[float | None] = []
    smoothed_column: list[float | None] = []

    references_by_indicator = {
        indicator_code: block_reference_values(frame, indicator_code)
        for indicator_code in frame["indicator_code"].unique()
    }

    for row in frame.to_dict("records"):
        indicator_code = row["indicator_code"]
        indicator = configuration.indicators[indicator_code]
        block_reference = references_by_indicator.get(indicator_code, {}).get(
            str(row.get("block_code"))
        )

        if row["is_missing"] or row["raw_value"] is None or pandas.isna(row["raw_value"]):
            block_reference_column.append(block_reference)
            smoothed_column.append(None)
            continue

        if indicator.smooth == "rate" and block_reference is not None:
            smoothed = smooth_rate(
                float(row["numerator"]),
                float(row["denominator"]),
                block_reference,
                configuration.rate_prior_strength_thousand_people,
            )
        elif indicator.smooth == "proportion" and block_reference is not None:
            smoothed = smooth_proportion(
                float(row["numerator"]),
                float(row["denominator"]),
                block_reference,
                configuration.proportion_prior_strength_people,
            )
        else:
            # smooth: none, or a block with nothing to borrow from.
            smoothed = float(row["raw_value"])

        block_reference_column.append(block_reference)
        smoothed_column.append(smoothed)

    frame["block_reference_value"] = block_reference_column
    frame["smoothed_value"] = smoothed_column
    return frame
