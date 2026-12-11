"""How much each weight actually matters. Section 13.4.

The weights in `config/scoring.yaml` are a judgement, not a measurement. Staff reviewing the
rankings are entitled to know which of those judgements the answer actually turns on: if moving a
weight by a fifth barely changes the order, arguing about it is wasted effort, and if it reorders
the top twenty then it deserves the argument.

Each indicator's weight is raised and lowered by twenty per cent in turn, everything else held
still, and the resulting ranking compared with the baseline.

    python -m tb_prioritisation.evaluation.weight_sensitivity
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas
from scipy.stats import spearmanr

from ..configuration import IndicatorDefinition, ScoringConfiguration
from ..scoring.risk_score import score_all_villages

WEIGHT_CHANGE = 0.20
TOP_VILLAGE_COUNT = 20

# The weight sensitivity table is written between these markers in the results note.
TABLE_START_MARKER = "<!-- weight sensitivity table: generated, do not edit by hand -->"
TABLE_END_MARKER = "<!-- end weight sensitivity table -->"


@dataclass
class SensitivityRow:
    indicator_code: str
    label: str
    baseline_weight: float
    changed_weight: float
    direction: str  # raised or lowered
    rank_correlation: float
    top_overlap: int

    @property
    def top_overlap_share(self) -> float:
        return self.top_overlap / TOP_VILLAGE_COUNT


def configuration_with_changed_weight(
    configuration: ScoringConfiguration, indicator_code: str, multiplier: float
) -> ScoringConfiguration:
    """Return the configuration with one weight scaled and everything else untouched."""
    changed_indicators = dict(configuration.indicators)
    original = changed_indicators[indicator_code]
    changed_indicators[indicator_code] = IndicatorDefinition(
        code=original.code,
        label=original.label,
        unit=original.unit,
        weight=original.weight * multiplier,
        zero_risk_at=original.zero_risk_at,
        full_risk_at=original.full_risk_at,
        smooth=original.smooth,
        max_age_days=original.max_age_days,
        reference_text=original.reference_text,
    )
    return ScoringConfiguration(
        indicators=changed_indicators,
        rate_prior_strength_thousand_people=configuration.rate_prior_strength_thousand_people,
        proportion_prior_strength_people=configuration.proportion_prior_strength_people,
        window_months=configuration.window_months,
        minimum_months_with_data=configuration.minimum_months_with_data,
        bands=configuration.bands,
        minimum_coverage=configuration.minimum_coverage,
        explanation_levels=configuration.explanation_levels,
        raw_text=configuration.raw_text,
    )


def ranking_of(scores) -> dict[str, int]:
    return {
        score.village_code: score.overall_rank
        for score in scores
        if score.overall_rank is not None
    }


def compare_rankings(baseline: dict[str, int], changed: dict[str, int]) -> tuple[float, int]:
    """Return how alike two rankings are, overall and at the top.

    Two numbers because they answer different questions. The correlation says whether the whole
    order held; the overlap says whether the villages anyone will actually visit held. A weight
    can leave the correlation near one and still swap half the top twenty.
    """
    shared_villages = sorted(set(baseline) & set(changed))
    if len(shared_villages) < 3:
        return 1.0, TOP_VILLAGE_COUNT

    correlation, _ = spearmanr(
        [baseline[code] for code in shared_villages],
        [changed[code] for code in shared_villages],
    )

    baseline_top = {code for code in baseline if baseline[code] <= TOP_VILLAGE_COUNT}
    changed_top = {code for code in changed if changed[code] <= TOP_VILLAGE_COUNT}
    return float(correlation), len(baseline_top & changed_top)


def sensitivity_rows(
    indicator_frame: pandas.DataFrame,
    village_frame: pandas.DataFrame,
    reporting_month: date,
    configuration: ScoringConfiguration,
) -> list[SensitivityRow]:
    """Score once per weight change and compare each result with the baseline."""
    baseline = ranking_of(
        score_all_villages(indicator_frame, village_frame, reporting_month, configuration)
    )

    rows: list[SensitivityRow] = []
    for indicator_code in configuration.indicator_codes:
        indicator = configuration.indicators[indicator_code]
        for direction, multiplier in (
            ("raised", 1 + WEIGHT_CHANGE),
            ("lowered", 1 - WEIGHT_CHANGE),
        ):
            changed_configuration = configuration_with_changed_weight(
                configuration, indicator_code, multiplier
            )
            changed = ranking_of(
                score_all_villages(
                    indicator_frame, village_frame, reporting_month, changed_configuration
                )
            )
            correlation, overlap = compare_rankings(baseline, changed)
            rows.append(
                SensitivityRow(
                    indicator_code=indicator_code,
                    label=indicator.label,
                    baseline_weight=indicator.weight,
                    changed_weight=round(indicator.weight * multiplier, 2),
                    direction=direction,
                    rank_correlation=correlation,
                    top_overlap=overlap,
                )
            )
    return rows


def build_markdown_table(rows: list[SensitivityRow]) -> str:
    """One line per indicator, showing the worse of its two directions."""
    by_indicator: dict[str, list[SensitivityRow]] = {}
    for row in rows:
        by_indicator.setdefault(row.indicator_code, []).append(row)

    lines = [
        f"Each weight raised and lowered by {int(WEIGHT_CHANGE * 100)}%, everything else held",
        f"still. Spearman is the rank correlation with the baseline over all ranked villages;",
        f"overlap is how many of the baseline's top {TOP_VILLAGE_COUNT} are still in the top",
        f"{TOP_VILLAGE_COUNT}. The lower of the two directions is shown, because that is the one",
        "that matters.",
        "",
        "| Indicator | Weight | Spearman | Top-20 overlap | How much it matters |",
        "|---|---|---|---|---|",
    ]
    # Biggest mover first, judged on both numbers: an indicator can hold the whole order and
    # still swap villages at the top, or move the order without changing who gets visited.
    ordered = sorted(
        by_indicator.items(),
        key=lambda item: (
            min(row.top_overlap for row in item[1]),
            min(row.rank_correlation for row in item[1]),
        ),
    )
    for _, indicator_rows in ordered:
        worst_correlation = min(row.rank_correlation for row in indicator_rows)
        worst_overlap = min(row.top_overlap for row in indicator_rows)
        first = indicator_rows[0]
        lines.append(
            f"| {first.label} | {first.baseline_weight:g} | {worst_correlation:.3f} | "
            f"{worst_overlap} of {TOP_VILLAGE_COUNT} | {_describe(worst_correlation, worst_overlap)} |"
        )
    return "\n".join(lines)


def _describe(correlation: float, overlap: int) -> str:
    """Put the two numbers into words, taking the worse of them.

    Both have to be good for a weight to be called unimportant. A weight that leaves the top
    twenty intact can still have shuffled everything below it, and a weight that holds the overall
    order can still have changed who is visited first.
    """
    if overlap >= TOP_VILLAGE_COUNT and correlation >= 0.995:
        return "barely at all"
    if overlap >= TOP_VILLAGE_COUNT - 1 and correlation >= 0.99:
        return "a little"
    if overlap >= TOP_VILLAGE_COUNT - 3 and correlation >= 0.97:
        return "noticeably"
    return "a great deal"


def write_table_into_results_note(table: str, results_note_path: Path) -> bool:
    """Replace the generated table in the results note, leaving the written text alone."""
    if not results_note_path.exists():
        return False
    text = results_note_path.read_text(encoding="utf-8")
    if TABLE_START_MARKER not in text or TABLE_END_MARKER not in text:
        return False
    replacement = f"{TABLE_START_MARKER}\n\n{table}\n\n{TABLE_END_MARKER}"
    updated = re.sub(
        re.escape(TABLE_START_MARKER) + r".*?" + re.escape(TABLE_END_MARKER),
        replacement.replace("\\", "\\\\"),
        text,
        flags=re.DOTALL,
    )
    results_note_path.write_text(updated, encoding="utf-8")
    return True


def run_sensitivity(project_root: Path = Path("."), reporting_month: date | None = None):
    """Read the published month from the database and report how much each weight matters."""
    from ..configuration import load_scoring_configuration
    from ..database import open_connection
    from ..pipeline_run import latest_reporting_month_available
    from ..scoring.runner import load_villages

    configuration = load_scoring_configuration(project_root)
    with open_connection() as connection:
        reporting_month = reporting_month or latest_reporting_month_available(connection)
        if reporting_month is None:
            raise RuntimeError("Nothing is loaded, so there is no month to analyse.")
        villages = load_villages(connection)
        indicator_frame = _read_indicator_frame(connection, reporting_month)

    if indicator_frame.empty:
        raise RuntimeError(
            f"No indicators are stored for {reporting_month:%Y-%m}. Run the scoring first:\n"
            "    python -m tb_prioritisation.scoring.runner"
        )
    return sensitivity_rows(indicator_frame, villages, reporting_month, configuration), reporting_month


def _read_indicator_frame(connection, reporting_month: date) -> pandas.DataFrame:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT village.village_code, indicator.indicator_code, indicator.raw_value,
                   indicator.smoothed_value, indicator.latest_as_of_date, indicator.is_missing
            FROM silver.village_indicator_value AS indicator
            JOIN silver.village AS village
              ON village.village_identifier = indicator.village_identifier
            WHERE indicator.reporting_month = %s
            """,
            (reporting_month,),
        )
        rows = cursor.fetchall()
    return pandas.DataFrame(
        rows,
        columns=[
            "village_code", "indicator_code", "raw_value", "smoothed_value",
            "latest_as_of_date", "is_missing",
        ],
    )


def main(argument_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tb_prioritisation.evaluation.weight_sensitivity",
        description="Report how much each scoring weight changes the ranking.",
    )
    parser.add_argument("--project-root", type=Path, default=Path("."))
    parser.add_argument("--reporting-month", default=None, help="YYYY-MM")
    arguments = parser.parse_args(argument_list)

    reporting_month = None
    if arguments.reporting_month:
        year_text, month_text = arguments.reporting_month.split("-")
        reporting_month = date(int(year_text), int(month_text), 1)

    rows, month_used = run_sensitivity(arguments.project_root, reporting_month)
    table = build_markdown_table(rows)
    print(f"Weight sensitivity for {month_used:%Y-%m}\n")
    print(table)

    results_note_path = arguments.project_root / "docs" / "results_note.md"
    if write_table_into_results_note(table, results_note_path):
        print(f"\nWrote the table into {results_note_path}")
    else:
        print(f"\n{results_note_path} has no generated-table markers, so nothing was written there")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
