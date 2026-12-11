"""Ingestion split into the three stages the pipeline runs as separate tasks.

Capture, check, then promote. Every new file is written to bronze exactly as received before any
rule is applied, so that a row rejected later can still be read back as it arrived. Validation
then marks what cannot be trusted, and only the rows nothing objected to are promoted to silver.

Running the three in order is the same work the single-command ingestion does, and that command
now calls these, so there is one implementation rather than two that can drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas

from .file_discovery import DiscoveredFile, discover_files, select_files_not_yet_loaded
from .loading import (
    BRONZE_COLUMNS_FOR_SOURCE,
    BRONZE_TABLE_FOR_SOURCE,
    already_loaded_files,
    finish_file_load,
    load_block_boundaries,
    load_district_boundaries,
    load_health_facilities,
    load_rows_into_bronze,
    load_villages,
    start_file_load,
    update_watermark,
    upsert_cases,
    upsert_measures,
)
from .quarantine import (
    mark_rejections_fixed,
    record_rejected_file,
    record_rejected_rows,
    record_row_warnings,
)
from .reference_data import (
    load_case_counts,
    load_previous_measure_averages,
    load_study_area_reference,
)
from .validation import (
    CASE_FILE_COLUMNS,
    MEASURE_FILE_COLUMNS,
    VILLAGE_FILE_COLUMNS,
    FileLevelRejection,
    apply_circuit_breaker,
    find_measure_warnings,
    validate_case_rows,
    validate_measure_rows,
    validate_village_rows,
)

# Boundary files go straight to silver, as section 7.1 says, because a polygon has no rows to
# quarantine: either the file parses as geometry or the whole file is rejected.
BOUNDARY_SOURCES = ("district_boundaries", "block_boundaries")
ROW_SOURCES = ("village_master", "health_facilities", "cases_monthly", "indicators_monthly")

REQUIRED_COLUMNS_FOR_SOURCE = {
    "indicators_monthly": MEASURE_FILE_COLUMNS,
    "cases_monthly": CASE_FILE_COLUMNS,
    "village_master": VILLAGE_FILE_COLUMNS,
    "health_facilities": ("facility_name", "latitude", "longitude"),
}


@dataclass
class ExtractedFile:
    """A file that reached bronze and is waiting to be checked."""

    file_load_identifier: int
    source_name: str
    file_name: str
    checksum: str
    reporting_month: date | None
    total_row_count: int

    def as_dictionary(self) -> dict:
        return {
            "file_load_identifier": self.file_load_identifier,
            "source_name": self.source_name,
            "file_name": self.file_name,
            "checksum": self.checksum,
            "reporting_month": self.reporting_month.isoformat() if self.reporting_month else None,
            "total_row_count": self.total_row_count,
        }

    @classmethod
    def from_dictionary(cls, values: dict) -> "ExtractedFile":
        month = values.get("reporting_month")
        return cls(
            file_load_identifier=int(values["file_load_identifier"]),
            source_name=values["source_name"],
            file_name=values["file_name"],
            checksum=values["checksum"],
            reporting_month=date.fromisoformat(month) if month else None,
            total_row_count=int(values["total_row_count"]),
        )


@dataclass
class StageReport:
    messages: list[str] = field(default_factory=list)
    loaded_file_count: int = 0
    skipped_file_count: int = 0
    quarantined_file_count: int = 0
    loaded_row_count: int = 0
    rejected_row_count: int = 0
    warning_count: int = 0
    warnings_by_rule: dict[str, int] = field(default_factory=dict)


def read_source_file(path: Path) -> pandas.DataFrame:
    try:
        return pandas.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    except Exception as error:  # noqa: BLE001 - any read failure rejects the whole file
        raise FileLevelRejection(f"the file could not be read: {error}") from error


# --- stage one: extract ---------------------------------------------------------------------------

def extract_new_files(
    connection, source_drop_folder: Path, report: StageReport | None = None
) -> list[ExtractedFile]:
    """Find files that have not been loaded, and write them to bronze exactly as received."""
    report = report or StageReport()
    discovered, unrecognised = discover_files(source_drop_folder)

    for path, reason in unrecognised:
        record_rejected_file(connection, "unknown", path.name, "", reason, path)
        report.quarantined_file_count += 1
        report.messages.append(f"quarantined {path.name}: {reason}")

    new_files = select_files_not_yet_loaded(discovered, already_loaded_files(connection))
    report.skipped_file_count = len(discovered) - len(new_files)

    extracted: list[ExtractedFile] = []
    for discovered_file in sorted(new_files, key=lambda item: (item.source_name, item.file_name)):
        try:
            extracted.append(_extract_one_file(connection, discovered_file, report))
        except FileLevelRejection as rejection:
            connection.rollback()
            record_rejected_file(
                connection, discovered_file.source_name, discovered_file.file_name,
                discovered_file.checksum, rejection.reason, discovered_file.path,
            )
            connection.commit()
            report.quarantined_file_count += 1
            report.messages.append(
                f"quarantined {discovered_file.file_name}: {rejection.reason}"
            )
    return [item for item in extracted if item is not None]


def _extract_one_file(
    connection, discovered_file: DiscoveredFile, report: StageReport
) -> ExtractedFile | None:
    source_name = discovered_file.source_name

    if source_name in BOUNDARY_SOURCES:
        file_load_identifier = start_file_load(
            connection, source_name, discovered_file.file_name, discovered_file.checksum, 0
        )
        feature_count = (
            load_district_boundaries(connection, discovered_file.path)
            if source_name == "district_boundaries"
            else load_block_boundaries(connection, discovered_file.path)
        )
        finish_file_load(connection, file_load_identifier, feature_count, 0)
        connection.commit()
        report.loaded_file_count += 1
        report.loaded_row_count += feature_count
        report.messages.append(
            f"loaded {discovered_file.file_name}: {feature_count} boundaries"
        )
        return None

    if source_name == "village_boundaries":
        # Loaded with village_master, which carries everything else a village needs.
        return None

    frame = read_source_file(discovered_file.path)
    required_columns = REQUIRED_COLUMNS_FOR_SOURCE.get(source_name, ())
    missing = [column for column in required_columns if column not in frame.columns]
    if missing:
        raise FileLevelRejection(f"the file has no {', '.join(missing)} column")
    if frame.empty:
        raise FileLevelRejection("the file holds no data rows")

    file_load_identifier = start_file_load(
        connection, source_name, discovered_file.file_name, discovered_file.checksum, len(frame)
    )
    load_rows_into_bronze(
        connection, source_name, frame, file_load_identifier, discovered_file.file_name
    )
    connection.commit()
    report.loaded_file_count += 1
    return ExtractedFile(
        file_load_identifier=file_load_identifier,
        source_name=source_name,
        file_name=discovered_file.file_name,
        checksum=discovered_file.checksum,
        reporting_month=discovered_file.reporting_month,
        total_row_count=len(frame),
    )


def bronze_rows(connection, source_name: str, file_load_identifier: int) -> pandas.DataFrame:
    """Read back a file's rows as they were received, in their original order."""
    table_name = BRONZE_TABLE_FOR_SOURCE[source_name]
    columns = BRONZE_COLUMNS_FOR_SOURCE[source_name]
    column_list = ", ".join(("source_row_number", *columns))
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {column_list} FROM {table_name} WHERE file_load_identifier = %s "
            "ORDER BY source_row_number",
            (file_load_identifier,),
        )
        rows = cursor.fetchall()
    return pandas.DataFrame(rows, columns=["source_row_number", *columns])


# --- stage two: validate ---------------------------------------------------------------------------

def validate_and_quarantine(
    connection,
    extracted_files: list[ExtractedFile],
    today: date,
    circuit_breaker_share: float,
    report: StageReport | None = None,
) -> StageReport:
    """Apply the section 10 rules to everything in bronze, and record what fails."""
    report = report or StageReport()

    for extracted in extracted_files:
        frame = bronze_rows(connection, extracted.source_name, extracted.file_load_identifier)
        if frame.empty:
            continue

        try:
            outcome = _validate_one(connection, extracted, frame, today)
            apply_circuit_breaker(outcome, len(frame), circuit_breaker_share)
        except FileLevelRejection as rejection:
            connection.rollback()
            record_rejected_file(
                connection, extracted.source_name, extracted.file_name, extracted.checksum,
                rejection.reason, None,
            )
            finish_file_load(connection, extracted.file_load_identifier, 0, len(frame))
            connection.commit()
            report.quarantined_file_count += 1
            report.rejected_row_count += len(frame)
            report.messages.append(f"quarantined {extracted.file_name}: {rejection.reason}")
            continue

        record_rejected_rows(
            connection, extracted.file_load_identifier, extracted.source_name,
            extracted.file_name, outcome.rejected_rows,
        )
        connection.commit()
        report.rejected_row_count += outcome.rejected_count
        if outcome.rejected_count:
            report.messages.append(
                f"{extracted.file_name}: {outcome.rejected_count} rows rejected"
            )
    return report


def _validate_one(connection, extracted: ExtractedFile, frame: pandas.DataFrame, today: date):
    if extracted.source_name == "village_master":
        return validate_village_rows(frame)
    if extracted.source_name == "health_facilities":
        from .validation import ValidationOutcome

        return ValidationOutcome(valid_rows=frame)

    reference = load_study_area_reference(connection)
    if not reference.village_codes:
        raise FileLevelRejection(
            "no study villages are in the database yet, so this file cannot be checked"
        )
    if extracted.source_name == "cases_monthly":
        return validate_case_rows(frame, reference.make_village_locator(), today)
    return validate_measure_rows(frame, reference.village_codes, today)


def rejected_row_numbers(connection, file_load_identifier: int) -> set[int]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT source_row_number FROM quarantine.rejected_record "
            "WHERE file_load_identifier = %s",
            (file_load_identifier,),
        )
        return {int(row[0]) for row in cursor.fetchall() if row[0] is not None}


def file_was_quarantined(connection, source_name: str, file_name: str, checksum: str) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT 1 FROM quarantine.rejected_file
            WHERE source_name = %s AND source_file_name = %s AND file_checksum = %s
            LIMIT 1
            """,
            (source_name, file_name, checksum),
        )
        return cursor.fetchone() is not None


# --- stage three: promote to silver -------------------------------------------------------------------

def load_silver(
    connection,
    extracted_files: list[ExtractedFile],
    source_drop_folder: Path,
    report: StageReport | None = None,
) -> StageReport:
    """Promote the rows nothing objected to, in the order later sources depend on."""
    report = report or StageReport()
    order = {name: position for position, name in enumerate(ROW_SOURCES)}

    for extracted in sorted(
        extracted_files, key=lambda item: (order.get(item.source_name, 99), item.file_name)
    ):
        if file_was_quarantined(
            connection, extracted.source_name, extracted.file_name, extracted.checksum
        ):
            continue

        frame = bronze_rows(connection, extracted.source_name, extracted.file_load_identifier)
        if frame.empty:
            continue
        rejected = rejected_row_numbers(connection, extracted.file_load_identifier)
        valid_rows = frame[~frame["source_row_number"].astype(int).isin(rejected)].copy()

        loaded_count = _promote_one(
            connection, extracted, valid_rows, source_drop_folder, report
        )
        finish_file_load(
            connection, extracted.file_load_identifier, loaded_count, len(rejected)
        )
        update_watermark(connection, extracted.source_name, extracted.reporting_month)
        connection.commit()
        report.loaded_row_count += loaded_count
    return report


def _promote_one(
    connection,
    extracted: ExtractedFile,
    valid_rows: pandas.DataFrame,
    source_drop_folder: Path,
    report: StageReport,
) -> int:
    source_name = extracted.source_name

    if source_name == "village_master":
        boundaries_path = source_drop_folder / "village_master" / "village_boundaries.geojson"
        if not boundaries_path.exists():
            raise FileLevelRejection("village_boundaries.geojson is missing")
        loaded = load_villages(connection, valid_rows, boundaries_path)
        report.messages.append(f"loaded {extracted.file_name}: {loaded} villages")
        return loaded

    if source_name == "health_facilities":
        loaded = load_health_facilities(connection, valid_rows, extracted.file_load_identifier)
        report.messages.append(f"loaded {extracted.file_name}: {loaded} facilities")
        return loaded

    if source_name == "cases_monthly":
        loaded = upsert_cases(connection, valid_rows, extracted.file_load_identifier)
        mark_rejections_fixed(
            connection, source_name,
            [str(value).strip() for value in valid_rows["case_identifier"]],
            extracted.file_load_identifier,
        )
        return loaded

    loaded = upsert_measures(connection, valid_rows, extracted.file_load_identifier)
    if extracted.reporting_month is not None:
        reference = load_study_area_reference(connection)
        warnings = find_measure_warnings(
            valid_rows,
            reference.populations,
            load_case_counts(connection, extracted.reporting_month),
            load_previous_measure_averages(connection, extracted.reporting_month),
        )
        record_row_warnings(
            connection, extracted.file_load_identifier, source_name, extracted.file_name, warnings
        )
        report.warning_count += len(warnings)
        for warning in warnings:
            report.warnings_by_rule[warning.rule_name] = (
                report.warnings_by_rule.get(warning.rule_name, 0) + 1
            )
    mark_rejections_fixed(
        connection, source_name,
        [
            f"{str(row['village_code']).strip()}|{str(row['measure_code']).strip()}|"
            f"{str(row['reporting_month']).strip()}"
            for row in valid_rows.to_dict("records")
        ],
        extracted.file_load_identifier,
    )
    return loaded


# --- full reload -----------------------------------------------------------------------------------

def truncate_silver_facts(connection) -> None:
    """Empty the silver fact tables so everything can be rebuilt from bronze.

    Bronze, gold history, quarantine and the operations log are never touched: they are the record
    of what arrived and what was done with it, and a reload is not a reason to lose it.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            """
            TRUNCATE silver.village_measure_monthly, silver.tuberculosis_case,
                     silver.village_indicator_value
            """
        )


def reload_silver_from_bronze(connection, report: StageReport | None = None) -> StageReport:
    """Rebuild silver from every file already in bronze, newest statement of each key winning."""
    report = report or StageReport()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT file_load_identifier, source_name, source_file_name, file_checksum, total_row_count
            FROM operations.file_load_log
            WHERE load_status <> 'QUARANTINED'
              AND source_name IN ('cases_monthly', 'indicators_monthly')
            ORDER BY source_name, source_file_name, file_load_identifier
            """
        )
        rows = cursor.fetchall()

    from .file_discovery import reporting_month_from_file_name

    extracted = [
        ExtractedFile(
            file_load_identifier=int(row[0]),
            source_name=str(row[1]),
            file_name=str(row[2]),
            checksum=str(row[3]),
            reporting_month=reporting_month_from_file_name(str(row[1]), str(row[2])),
            total_row_count=int(row[4]),
        )
        for row in rows
    ]
    return load_silver(connection, extracted, Path("."), report)
