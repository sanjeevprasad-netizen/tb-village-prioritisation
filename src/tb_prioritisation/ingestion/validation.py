"""The validation rules of specification section 10, as pure functions on dataframes.

Nothing here touches the database. Every rule takes the rows exactly as they were read from the
file, as text, together with whatever reference data it needs, and returns the rows that may be
loaded alongside the rows that must be quarantined. Keeping the rules separate from loading is
what lets them be tested one by one.

A rejected row never silently disappears: it comes back with the name of the rule that caught it
and a sentence saying what was wrong, both of which are stored in quarantine.rejected_record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable

import pandas

KNOWN_MEASURE_CODES = frozenset(
    {
        "PEOPLE_SCREENED",
        "PRESUMPTIVE_CASES",
        "CONFIRMED_CASES",
        "SCREENED_CONTACTS",
        "ASHA_WORKER_COUNT",
    }
)

MEASURE_FILE_COLUMNS = ("village_code", "reporting_month", "measure_code", "measure_value", "as_of_date")
CASE_FILE_COLUMNS = ("case_identifier", "notified_date", "latitude", "longitude")
VILLAGE_FILE_COLUMNS = ("village_code", "village_name", "population", "latitude", "longitude")


@dataclass
class RejectedRow:
    source_row_number: int
    natural_key: str
    original_row: dict
    failed_rule_name: str
    failure_detail: str


@dataclass
class WarningRow:
    source_row_number: int
    natural_key: str
    rule_name: str
    detail: str


@dataclass
class ValidationOutcome:
    """What validating one file produced."""

    valid_rows: pandas.DataFrame
    rejected_rows: list[RejectedRow] = field(default_factory=list)
    warnings: list[WarningRow] = field(default_factory=list)

    @property
    def rejected_count(self) -> int:
        return len(self.rejected_rows)


class FileLevelRejection(Exception):
    """The whole file is unusable, so none of its rows are loaded."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --- helpers -----------------------------------------------------------------------------------

def _parse_date(value: object) -> date | None:
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, date_format).date()
        except ValueError:
            continue
    return None


def _parse_number(value: object) -> float | None:
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _is_blank(value: object) -> bool:
    return value is None or str(value).strip() == "" or str(value).strip().lower() == "nan"


def check_required_columns(frame: pandas.DataFrame, required_columns: Iterable[str]) -> None:
    """Raise FileLevelRejection when a column the loader needs is not in the file."""
    missing_columns = [column for column in required_columns if column not in frame.columns]
    if missing_columns:
        raise FileLevelRejection(
            f"the file has no {', '.join(missing_columns)} column"
        )
    if frame.empty:
        raise FileLevelRejection("the file holds no data rows")


def apply_circuit_breaker(
    outcome: ValidationOutcome, total_row_count: int, maximum_rejected_share: float
) -> None:
    """Reject the whole file when too much of it is bad.

    A file where one row in twenty is wrong is a file with a few mistakes. A file where one row in
    five is wrong is a file produced by something that has gone wrong, and loading the half of it
    that happens to parse would put a misleading picture in front of staff.
    """
    if total_row_count == 0:
        return
    rejected_share = outcome.rejected_count / total_row_count
    if rejected_share > maximum_rejected_share:
        raise FileLevelRejection(
            f"too many rejected rows: {outcome.rejected_count} of {total_row_count} "
            f"({rejected_share:.0%}) is above the limit of {maximum_rejected_share:.0%}"
        )


# --- measures ----------------------------------------------------------------------------------

def validate_measure_rows(
    frame: pandas.DataFrame,
    known_village_codes: set[str],
    today: date,
) -> ValidationOutcome:
    """Apply every measure rule from section 10.2.

    An empty measure_value is not an error: the file is saying the value was not reported, which
    the pipeline records as missing. Only a value that is present and unusable is rejected.
    """
    check_required_columns(frame, MEASURE_FILE_COLUMNS)
    frame = frame.reset_index(drop=True)

    duplicate_keys = _duplicate_measure_keys(frame)

    kept_positions: list[int] = []
    rejected_rows: list[RejectedRow] = []

    for position, row in enumerate(frame.to_dict("records")):
        village_code = str(row.get("village_code", "")).strip()
        measure_code = str(row.get("measure_code", "")).strip()
        reporting_month_text = str(row.get("reporting_month", "")).strip()
        natural_key = f"{village_code}|{measure_code}|{reporting_month_text}"
        # Bronze keeps the row's place in its original file; otherwise count from the file itself,
        # where row 1 is the header.
        source_row_number = int(row.get("source_row_number") or position + 2)

        def reject(rule_name: str, detail: str) -> None:
            rejected_rows.append(
                RejectedRow(source_row_number, natural_key, row, rule_name, detail)
            )

        if village_code not in known_village_codes:
            reject("VILLAGE_CODE_NOT_KNOWN", f"village code '{village_code}' is not a study village")
            continue
        if measure_code not in KNOWN_MEASURE_CODES:
            reject("MEASURE_CODE_NOT_KNOWN", f"measure code '{measure_code}' is not recognised")
            continue

        reporting_month = _parse_date(reporting_month_text)
        if reporting_month is None or reporting_month.day != 1:
            reject(
                "REPORTING_MONTH_NOT_FIRST_OF_MONTH",
                f"reporting month '{reporting_month_text}' is not the first day of a month",
            )
            continue
        if reporting_month > today:
            reject(
                "REPORTING_MONTH_IN_FUTURE",
                f"reporting month {reporting_month.isoformat()} is after today",
            )
            continue

        measure_value = row.get("measure_value")
        if not _is_blank(measure_value):
            parsed_value = _parse_number(measure_value)
            if parsed_value is None:
                reject("MEASURE_VALUE_NOT_A_NUMBER", f"value '{measure_value}' is not a number")
                continue
            if parsed_value < 0:
                reject("MEASURE_VALUE_NEGATIVE", f"value {parsed_value:g} is negative")
                continue

        as_of_date_text = row.get("as_of_date")
        if _is_blank(as_of_date_text):
            reject("AS_OF_DATE_MISSING", "as_of_date is empty")
            continue
        as_of_date = _parse_date(as_of_date_text)
        if as_of_date is None:
            reject("AS_OF_DATE_NOT_A_DATE", f"as_of_date '{as_of_date_text}' is not a date")
            continue
        if as_of_date > today:
            reject("AS_OF_DATE_IN_FUTURE", f"as_of_date {as_of_date.isoformat()} is after today")
            continue

        if natural_key in duplicate_keys:
            # Every copy is rejected: with two values for one key there is no way to tell which
            # one the source system meant.
            reject(
                "DUPLICATE_KEY_WITHIN_FILE",
                f"the key {natural_key} appears {duplicate_keys[natural_key]} times in this file",
            )
            continue

        kept_positions.append(position)

    valid_rows = frame.iloc[kept_positions].copy()
    return ValidationOutcome(valid_rows=valid_rows, rejected_rows=rejected_rows)


def _duplicate_measure_keys(frame: pandas.DataFrame) -> dict[str, int]:
    keys = (
        frame["village_code"].astype(str).str.strip()
        + "|"
        + frame["measure_code"].astype(str).str.strip()
        + "|"
        + frame["reporting_month"].astype(str).str.strip()
    )
    counts = keys.value_counts()
    return {key: int(count) for key, count in counts.items() if count > 1}


def find_measure_warnings(
    valid_rows: pandas.DataFrame,
    village_populations: dict[str, float],
    case_counts_by_village_and_month: dict[tuple[str, str], int],
    previous_average_by_village_and_measure: dict[tuple[str, str], float],
) -> list[WarningRow]:
    """Apply the section 10.3 rules, which record a concern but still load the row."""
    warnings: list[WarningRow] = []
    rows_by_key: dict[tuple[str, str], dict[str, float]] = {}

    for position, row in enumerate(valid_rows.to_dict("records")):
        village_code = str(row["village_code"]).strip()
        reporting_month = str(row["reporting_month"]).strip()
        measure_code = str(row["measure_code"]).strip()
        measure_value = _parse_number(row.get("measure_value"))
        if measure_value is None:
            continue
        rows_by_key.setdefault((village_code, reporting_month), {})[measure_code] = measure_value

        natural_key = f"{village_code}|{measure_code}|{reporting_month}"
        source_row_number = position + 2

        if measure_code == "PEOPLE_SCREENED":
            population = village_populations.get(village_code)
            if population is not None and measure_value > population:
                warnings.append(
                    WarningRow(
                        source_row_number,
                        natural_key,
                        "SCREENED_MORE_THAN_POPULATION",
                        f"{measure_value:g} people screened in a village of {population:g}",
                    )
                )

        previous_average = previous_average_by_village_and_measure.get((village_code, measure_code))
        if previous_average is not None and previous_average > 0 and measure_value > 5 * previous_average:
            warnings.append(
                WarningRow(
                    source_row_number,
                    natural_key,
                    "VALUE_FAR_ABOVE_RECENT_AVERAGE",
                    f"{measure_value:g} is more than five times the previous 12-month average "
                    f"of {previous_average:.1f}",
                )
            )

    for (village_code, reporting_month), measures in rows_by_key.items():
        screened_contacts = measures.get("SCREENED_CONTACTS")
        people_screened = measures.get("PEOPLE_SCREENED")
        if (
            screened_contacts is not None
            and people_screened is not None
            and screened_contacts > people_screened
        ):
            warnings.append(
                WarningRow(
                    0,
                    f"{village_code}|SCREENED_CONTACTS|{reporting_month}",
                    "CONTACTS_MORE_THAN_SCREENED",
                    f"{screened_contacts:g} contacts from {people_screened:g} people screened",
                )
            )

        confirmed_cases = measures.get("CONFIRMED_CASES")
        if confirmed_cases is not None:
            case_row_count = case_counts_by_village_and_month.get(
                (village_code, reporting_month), 0
            )
            if confirmed_cases != case_row_count:
                warnings.append(
                    WarningRow(
                        0,
                        f"{village_code}|CONFIRMED_CASES|{reporting_month}",
                        "CONFIRMED_CASES_DISAGREE_WITH_CASE_FILE",
                        f"the measure says {confirmed_cases:g} but {case_row_count} case rows "
                        "were loaded for that village and month",
                    )
                )
    return warnings


# --- cases -------------------------------------------------------------------------------------

def validate_case_rows(
    frame: pandas.DataFrame,
    village_locator,
    today: date,
) -> ValidationOutcome:
    """Apply every case rule from section 10.2.

    `village_locator` is called with a longitude and latitude and returns the village code the
    point falls in, or None. Passing it in keeps this function independent of PostGIS, so the
    rules can be tested without a database.
    """
    check_required_columns(frame, CASE_FILE_COLUMNS)
    frame = frame.reset_index(drop=True)

    identifier_counts = (
        frame["case_identifier"].astype(str).str.strip().value_counts().to_dict()
    )

    kept_positions: list[int] = []
    rejected_rows: list[RejectedRow] = []
    assigned_village_codes: list[str] = []

    for position, row in enumerate(frame.to_dict("records")):
        case_identifier = str(row.get("case_identifier", "")).strip()
        natural_key = case_identifier
        source_row_number = int(row.get("source_row_number") or position + 2)

        def reject(rule_name: str, detail: str) -> None:
            rejected_rows.append(
                RejectedRow(source_row_number, natural_key, row, rule_name, detail)
            )

        if not case_identifier or case_identifier.lower() == "nan":
            reject("CASE_IDENTIFIER_MISSING", "the case identifier is empty")
            continue
        if identifier_counts.get(case_identifier, 0) > 1:
            reject(
                "CASE_IDENTIFIER_DUPLICATED_IN_FILE",
                f"case identifier {case_identifier} appears "
                f"{identifier_counts[case_identifier]} times in this file",
            )
            continue

        latitude = _parse_number(row.get("latitude"))
        longitude = _parse_number(row.get("longitude"))
        if latitude is None or longitude is None:
            reject(
                "CASE_LOCATION_NOT_A_NUMBER",
                f"latitude '{row.get('latitude')}' or longitude '{row.get('longitude')}' "
                "is not a number",
            )
            continue

        notified_date = _parse_date(row.get("notified_date"))
        if notified_date is None:
            reject(
                "NOTIFIED_DATE_NOT_A_DATE",
                f"notified date '{row.get('notified_date')}' is not a date",
            )
            continue
        if notified_date > today:
            reject(
                "NOTIFIED_DATE_IN_FUTURE",
                f"notified date {notified_date.isoformat()} is after today",
            )
            continue

        village_code = village_locator(longitude, latitude)
        if village_code is None:
            reject(
                "CASE_OUTSIDE_EVERY_VILLAGE",
                f"the point ({longitude:.5f}, {latitude:.5f}) is outside every study village",
            )
            continue

        kept_positions.append(position)
        assigned_village_codes.append(village_code)

    valid_rows = frame.iloc[kept_positions].copy()
    valid_rows["village_code"] = assigned_village_codes
    return ValidationOutcome(valid_rows=valid_rows, rejected_rows=rejected_rows)


# --- villages ----------------------------------------------------------------------------------

def validate_village_rows(frame: pandas.DataFrame) -> ValidationOutcome:
    """Apply the village master rules: a village needs a usable population to be a denominator."""
    check_required_columns(frame, VILLAGE_FILE_COLUMNS)
    frame = frame.reset_index(drop=True)

    kept_positions: list[int] = []
    rejected_rows: list[RejectedRow] = []

    for position, row in enumerate(frame.to_dict("records")):
        village_code = str(row.get("village_code", "")).strip()
        source_row_number = int(row.get("source_row_number") or position + 2)

        population = _parse_number(row.get("population"))
        if population is None:
            rejected_rows.append(
                RejectedRow(
                    source_row_number, village_code, row, "POPULATION_MISSING",
                    "population is empty or not a number",
                )
            )
            continue
        if population <= 0:
            rejected_rows.append(
                RejectedRow(
                    source_row_number, village_code, row, "POPULATION_NOT_POSITIVE",
                    f"population {population:g} is not above zero",
                )
            )
            continue
        kept_positions.append(position)

    return ValidationOutcome(valid_rows=frame.iloc[kept_positions].copy(), rejected_rows=rejected_rows)
