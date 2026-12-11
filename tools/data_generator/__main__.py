"""Generate the synthetic monthly files that stand in for the external source systems.

Run it from the repository root, after the reference data preparation:

    python -m tools.data_generator --months 24 --seed 42 --end-month 2026-11

The same seed always produces the same files, down to the case identifiers.

All TB measures and case locations written here are invented. Only the villages, their
populations, their boundaries and the health facilities are real.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import numpy

from .case_generation import (
    generate_background_cases,
    generate_planted_clusters,
    reporting_months,
)
from .configuration import GenerationConfiguration, GeneratorInputError
from .measure_generation import generate_measures
from .problem_injection import build_bad_rows, inject_problems
from .village_context import load_village_context
from .writers import (
    clear_generated_files,
    write_case_month,
    write_indicator_month,
    write_planted_truth,
)


def parse_month(month_text: str) -> date:
    try:
        year_text, month_text_part = month_text.split("-")
        return date(int(year_text), int(month_text_part), 1)
    except (ValueError, IndexError) as error:
        raise argparse.ArgumentTypeError(
            f"'{month_text}' is not a month in the form YYYY-MM, such as 2026-11."
        ) from error


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.data_generator",
        description="Write synthetic monthly indicator and case files for the study villages.",
    )
    parser.add_argument("--months", type=int, default=24, help="How many months to write")
    parser.add_argument("--seed", type=int, default=42, help="Random seed; same seed, same files")
    parser.add_argument(
        "--end-month", type=parse_month, required=True, help="Last month to write, as YYYY-MM"
    )
    parser.add_argument("--project-root", type=Path, default=Path("."), help="Repository root")
    parser.add_argument(
        "--inject-bad-rows",
        action="store_true",
        help="Also write one file with rows that must be rejected and one with a missing column",
    )
    return parser


def main(argument_list: list[str] | None = None) -> int:
    arguments = build_argument_parser().parse_args(argument_list)
    configuration = GenerationConfiguration(
        end_month=arguments.end_month,
        month_count=arguments.months,
        random_seed=arguments.seed,
        project_root=arguments.project_root,
        inject_bad_rows=arguments.inject_bad_rows,
    )
    try:
        return _generate(configuration)
    except (GeneratorInputError, ValueError) as error:
        print("\nSTOPPED. No files have been written.\n", file=sys.stderr)
        print(str(error), file=sys.stderr)
        return 1


def _generate(configuration: GenerationConfiguration) -> int:
    random_generator = numpy.random.default_rng(configuration.random_seed)

    print("Step 1: reading the reference data")
    context = load_village_context(configuration, random_generator)
    village_codes = context.village_codes
    print(f"  {len(village_codes)} villages, {int(context.populations.sum()):,} people")

    months = reporting_months(configuration.end_month, configuration.month_count)
    print(f"  {len(months)} months, {months[0]:%Y-%m} to {months[-1]:%Y-%m}")

    print("Step 2: background cases")
    case_collection = generate_background_cases(context, configuration, months, random_generator)
    print(f"  {len(case_collection.cases)} cases")

    print("Step 3: planted clusters")
    planted_cases = generate_planted_clusters(context, configuration, months, random_generator)
    cluster_sizes = {}
    for case in planted_cases:
        cluster_sizes[case.planted_cluster_number] = (
            cluster_sizes.get(case.planted_cluster_number, 0) + 1
        )
    print(f"  {len(planted_cases)} cases in {len(cluster_sizes)} clusters: {cluster_sizes}")
    case_collection.cases.extend(planted_cases)

    print("Step 4: monthly measures")
    measure_frame = generate_measures(
        context, configuration, months, case_collection, random_generator
    )
    print(f"  {len(measure_frame)} measure rows")

    print("Step 5: deliberate problems")
    measure_frame, problem_summary = inject_problems(
        measure_frame, configuration, village_codes, months, random_generator
    )
    for line in problem_summary.describe():
        print(f"  {line}")

    print("Step 6: writing files")
    _write_everything(configuration, measure_frame, case_collection, months, village_codes)

    print("\nDone. Synthetic files are in data/source_drops/ and data/planted_truth/.")
    print("Every TB measure and case location in them is invented.")
    return 0


def _write_everything(
    configuration: GenerationConfiguration,
    measure_frame,
    case_collection,
    months: list[date],
    village_codes: list[str],
) -> None:
    clear_generated_files(configuration.indicators_folder, "indicators_*.csv")
    clear_generated_files(configuration.cases_folder, "cases_*.csv")

    cases_by_month: dict[date, list] = {month_start: [] for month_start in months}
    for case in case_collection.cases:
        month_start = date(case.notified_date.year, case.notified_date.month, 1)
        cases_by_month.setdefault(month_start, []).append(case)

    for month_start in months:
        month_rows = measure_frame[measure_frame["reporting_month"] == month_start]
        write_indicator_month(month_rows, month_start, configuration.indicators_folder)
        month_cases = sorted(
            cases_by_month.get(month_start, []), key=lambda case: case.case_identifier
        )
        write_case_month(month_cases, month_start, configuration.cases_folder)

    truth_path = write_planted_truth(case_collection.cases, configuration.planted_truth_folder)
    print(f"  wrote {len(months)} indicator files and {len(months)} case files")
    print(f"  wrote {truth_path}")

    if configuration.inject_bad_rows:
        _write_bad_files(configuration, measure_frame, months, village_codes)


def _write_bad_files(
    configuration: GenerationConfiguration,
    measure_frame,
    months: list[date],
    village_codes: list[str],
) -> None:
    """Overwrite two months with files the validation rules must catch."""
    month_with_bad_rows = months[len(months) // 2]
    bad_row_frame = build_bad_rows(measure_frame, month_with_bad_rows, village_codes)
    bad_row_path = write_indicator_month(
        bad_row_frame, month_with_bad_rows, configuration.indicators_folder
    )

    month_with_missing_column = months[len(months) // 2 + 1]
    missing_column_frame = measure_frame[
        measure_frame["reporting_month"] == month_with_missing_column
    ]
    missing_column_path = write_indicator_month(
        missing_column_frame,
        month_with_missing_column,
        configuration.indicators_folder,
        drop_column="as_of_date",
    )
    print(f"  wrote bad rows into {bad_row_path.name} (negative value, unknown village, duplicate)")
    print(f"  wrote {missing_column_path.name} without its as_of_date column")


if __name__ == "__main__":
    raise SystemExit(main())
