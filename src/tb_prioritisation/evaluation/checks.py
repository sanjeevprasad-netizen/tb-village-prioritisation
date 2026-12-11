"""Data quality checks and run metrics. Sections 13.2 and 13.3.

The checks divide into two kinds, and the difference decides whether anyone is woken up. An ERROR
means the run is not fit to publish: the last good run stays live and the map does not change. A
WARNING means something is worth looking at but the run is still better than nothing.

Every check records what it saw and what it was compared against, so a failure can be understood
from the status page without opening the database.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

INSUFFICIENT_DATA_BAND = "INSUFFICIENT_DATA"
VALID_BANDS = frozenset({"LOW", "MODERATE", "HIGH", "CRITICAL", INSUFFICIENT_DATA_BAND})

MAXIMUM_INSUFFICIENT_SHARE = 0.20
MAXIMUM_STALE_SHARE = 0.25
MAXIMUM_MONTHLY_ROW_COUNT_CHANGE = 0.30


@dataclass
class CheckResult:
    check_name: str
    checked_object: str
    severity: str  # ERROR or WARNING
    check_status: str  # PASSED or FAILED
    observed_value: float | None = None
    threshold_value: float | None = None
    detail: dict | None = None

    @property
    def failed(self) -> bool:
        return self.check_status == "FAILED"


def _result(
    name: str, obj: str, severity: str, passed: bool, observed=None, threshold=None, detail=None
) -> CheckResult:
    return CheckResult(
        check_name=name,
        checked_object=obj,
        severity=severity,
        check_status="PASSED" if passed else "FAILED",
        observed_value=observed,
        threshold_value=threshold,
        detail=detail,
    )


def run_data_quality_checks(
    connection, pipeline_run_identifier: int, reporting_month: date
) -> list[CheckResult]:
    """Run every check from section 13.2 against what this run has written."""
    results: list[CheckResult] = []

    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM silver.village")
        village_count = int(cursor.fetchone()[0])

        cursor.execute(
            "SELECT count(*) FROM gold.village_risk_score WHERE pipeline_run_identifier = %s",
            (pipeline_run_identifier,),
        )
        score_count = int(cursor.fetchone()[0])
        results.append(
            _result(
                "every_village_has_exactly_one_score", "gold.village_risk_score", "ERROR",
                score_count == village_count, score_count, village_count,
            )
        )

        cursor.execute(
            """
            SELECT count(*) FROM gold.village_risk_score
            WHERE pipeline_run_identifier = %s
              AND (risk_score < 0 OR risk_score > 100 OR risk_band <> ALL(%s))
            """,
            (pipeline_run_identifier, list(VALID_BANDS)),
        )
        invalid_count = int(cursor.fetchone()[0])
        results.append(
            _result(
                "scores_in_range_and_bands_valid", "gold.village_risk_score", "ERROR",
                invalid_count == 0, invalid_count, 0,
            )
        )

        cursor.execute(
            """
            SELECT count(*) FROM silver.tuberculosis_case AS c
            LEFT JOIN silver.village AS v ON v.village_identifier = c.village_identifier
            WHERE v.village_identifier IS NULL
            """
        )
        orphan_cases = int(cursor.fetchone()[0])
        results.append(
            _result(
                "no_case_outside_the_selected_villages", "silver.tuberculosis_case", "ERROR",
                orphan_cases == 0, orphan_cases, 0,
            )
        )

        cursor.execute(
            """
            SELECT count(*) FROM gold.village_risk_score
            WHERE pipeline_run_identifier = %s AND risk_band = %s
            """,
            (pipeline_run_identifier, INSUFFICIENT_DATA_BAND),
        )
        insufficient_count = int(cursor.fetchone()[0])
        insufficient_share = insufficient_count / village_count if village_count else 0.0
        results.append(
            _result(
                "insufficient_data_villages_within_limit", "gold.village_risk_score", "ERROR",
                insufficient_share <= MAXIMUM_INSUFFICIENT_SHARE,
                round(insufficient_share, 4), MAXIMUM_INSUFFICIENT_SHARE,
                {"insufficient_count": insufficient_count, "village_count": village_count},
            )
        )

        cursor.execute(
            """
            SELECT count(*) FROM quarantine.rejected_file
            WHERE resolution_status = 'OPEN' AND rejected_at > now() - INTERVAL '1 day'
            """
        )
        recent_rejected_files = int(cursor.fetchone()[0])
        results.append(
            _result(
                "no_file_rejected_in_this_run", "quarantine.rejected_file", "WARNING",
                recent_rejected_files == 0, recent_rejected_files, 0,
            )
        )

        cursor.execute(
            """
            SELECT count(*) FROM gold.village_risk_score
            WHERE pipeline_run_identifier = %s AND has_stale_data
            """,
            (pipeline_run_identifier,),
        )
        stale_count = int(cursor.fetchone()[0])
        stale_share = stale_count / village_count if village_count else 0.0
        results.append(
            _result(
                "stale_villages_within_limit", "gold.village_risk_score", "WARNING",
                stale_share <= MAXIMUM_STALE_SHARE, round(stale_share, 4), MAXIMUM_STALE_SHARE,
                {"stale_count": stale_count},
            )
        )

        results.append(_monthly_row_count_check(cursor, reporting_month))
        results.append(_rank_stability_check(cursor, pipeline_run_identifier))

    return results


def _monthly_row_count_check(cursor, reporting_month: date) -> CheckResult:
    """A month far smaller or larger than the one before it usually means a partial file."""
    cursor.execute(
        """
        SELECT reporting_month, count(*)
        FROM silver.village_measure_monthly
        WHERE reporting_month <= %s
        GROUP BY reporting_month
        ORDER BY reporting_month DESC
        LIMIT 2
        """,
        (reporting_month,),
    )
    rows = cursor.fetchall()
    if len(rows) < 2 or int(rows[1][1]) == 0:
        return _result(
            "monthly_row_count_steady", "silver.village_measure_monthly", "WARNING", True,
            None, MAXIMUM_MONTHLY_ROW_COUNT_CHANGE, {"reason": "no earlier month to compare"},
        )
    this_month, previous_month = int(rows[0][1]), int(rows[1][1])
    change = abs(this_month - previous_month) / previous_month
    return _result(
        "monthly_row_count_steady", "silver.village_measure_monthly", "WARNING",
        change <= MAXIMUM_MONTHLY_ROW_COUNT_CHANGE, round(change, 4),
        MAXIMUM_MONTHLY_ROW_COUNT_CHANGE,
        {"this_month": this_month, "previous_month": previous_month},
    )


def _rank_stability_check(cursor, pipeline_run_identifier: int) -> CheckResult:
    """Compare this run's ranking with the last published one, when the configuration is unchanged.

    A weight change is supposed to move the ranking, so comparing across one would flag the very
    thing it was asked to do. The check only applies when the configuration is the same.
    """
    cursor.execute(
        """
        SELECT previous.pipeline_run_identifier
        FROM operations.pipeline_run AS previous
        JOIN operations.pipeline_run AS current
          ON current.pipeline_run_identifier = %s
        WHERE previous.run_status = 'PUBLISHED'
          AND previous.pipeline_run_identifier < %s
          AND previous.configuration_version_identifier = current.configuration_version_identifier
        ORDER BY previous.pipeline_run_identifier DESC
        LIMIT 1
        """,
        (pipeline_run_identifier, pipeline_run_identifier),
    )
    row = cursor.fetchone()
    if row is None:
        return _result(
            "rank_stability", "gold.village_risk_score", "WARNING", True, None, None,
            {"reason": "no earlier published run on the same configuration"},
        )

    previous_run = int(row[0])
    cursor.execute(
        """
        SELECT corr(current_score.overall_rank::float, previous_score.overall_rank::float)
        FROM gold.village_risk_score AS current_score
        JOIN gold.village_risk_score AS previous_score
          ON previous_score.village_identifier = current_score.village_identifier
         AND previous_score.pipeline_run_identifier = %s
        WHERE current_score.pipeline_run_identifier = %s
          AND current_score.overall_rank IS NOT NULL
          AND previous_score.overall_rank IS NOT NULL
        """,
        (previous_run, pipeline_run_identifier),
    )
    correlation = cursor.fetchone()[0]
    if correlation is None:
        return _result(
            "rank_stability", "gold.village_risk_score", "WARNING", True, None, 0.85,
            {"reason": "not enough ranked villages in both runs"},
        )
    return _result(
        "rank_stability", "gold.village_risk_score", "WARNING", float(correlation) >= 0.85,
        round(float(correlation), 4), 0.85, {"compared_with_run": previous_run},
    )


def store_check_results(connection, pipeline_run_identifier: int, results: list[CheckResult]) -> None:
    import json

    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO operations.data_quality_check_result
                (pipeline_run_identifier, check_name, checked_object, severity, check_status,
                 observed_value, threshold_value, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            """,
            [
                (
                    pipeline_run_identifier, result.check_name, result.checked_object,
                    result.severity, result.check_status, result.observed_value,
                    result.threshold_value, json.dumps(result.detail or {}),
                )
                for result in results
            ],
        )


def failed_error_checks(results: list[CheckResult]) -> list[CheckResult]:
    """The checks that must stop a run being published."""
    return [result for result in results if result.failed and result.severity == "ERROR"]
