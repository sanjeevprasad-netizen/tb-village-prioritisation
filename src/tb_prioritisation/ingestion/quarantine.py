"""Recording what was rejected, and clearing it when corrected data arrives.

Rejected files are kept in the database rather than in a folder, so that an operator looking at
the status page sees everything in one place and nothing depends on a path staying put.

Nothing is ever dropped quietly. While a rejection is open the last published run stays live and
the village keeps its older values, becoming stale or missing by the normal rules.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..database import open_connection
from .validation import RejectedRow, WarningRow


def record_rejected_file(
    connection,
    source_name: str,
    source_file_name: str,
    file_checksum: str,
    rejection_reason: str,
    file_path: Path | None = None,
) -> int:
    """Store a whole rejected file, with its contents, so it can be looked at later."""
    file_content = None
    if file_path is not None and file_path.exists():
        file_content = file_path.read_bytes()

    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO quarantine.rejected_file
                (source_name, source_file_name, file_checksum, rejection_reason, file_content)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING rejected_file_identifier
            """,
            (source_name, source_file_name, file_checksum, rejection_reason, file_content),
        )
        return int(cursor.fetchone()[0])


def record_rejected_rows(
    connection,
    file_load_identifier: int | None,
    source_name: str,
    source_file_name: str,
    rejected_rows: list[RejectedRow],
) -> int:
    """Store every rejected row with the rule that caught it."""
    if not rejected_rows:
        return 0
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO quarantine.rejected_record
                (file_load_identifier, source_name, source_file_name, source_row_number,
                 natural_key, original_row, failed_rule_name, failure_detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    file_load_identifier,
                    source_name,
                    source_file_name,
                    rejected_row.source_row_number,
                    rejected_row.natural_key,
                    json.dumps(
                        {key: ("" if value is None else str(value))
                         for key, value in rejected_row.original_row.items()}
                    ),
                    rejected_row.failed_rule_name,
                    rejected_row.failure_detail,
                )
                for rejected_row in rejected_rows
            ],
        )
    return len(rejected_rows)


def record_row_warnings(
    connection,
    file_load_identifier: int | None,
    source_name: str,
    source_file_name: str,
    warnings: list[WarningRow],
) -> int:
    """Store the section 10.3 warnings. The rows themselves have already loaded."""
    if not warnings:
        return 0
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO operations.row_warning
                (file_load_identifier, source_name, source_file_name, source_row_number,
                 natural_key, rule_name, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    file_load_identifier,
                    source_name,
                    source_file_name,
                    warning.source_row_number,
                    warning.natural_key,
                    warning.rule_name,
                    warning.detail,
                )
                for warning in warnings
            ],
        )
    return len(warnings)


def mark_rejections_fixed(
    connection, source_name: str, natural_keys: list[str], file_load_identifier: int
) -> int:
    """Close any open rejection whose key has now loaded successfully."""
    if not natural_keys:
        return 0
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE quarantine.rejected_record
            SET resolution_status = 'FIXED',
                resolved_at = now(),
                resolved_by_file_load_identifier = %s
            WHERE resolution_status = 'OPEN'
              AND source_name = %s
              AND natural_key = ANY(%s)
            """,
            (file_load_identifier, source_name, natural_keys),
        )
        return cursor.rowcount


def count_open_rejections(connection) -> dict[str, int]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM quarantine.rejected_file WHERE resolution_status = 'OPEN'"
        )
        open_file_count = int(cursor.fetchone()[0])
        cursor.execute(
            "SELECT count(*) FROM quarantine.rejected_record WHERE resolution_status = 'OPEN'"
        )
        open_record_count = int(cursor.fetchone()[0])
    return {"open_rejected_files": open_file_count, "open_rejected_records": open_record_count}


# --- command line ------------------------------------------------------------------------------

def _list_open_items(connection) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT rejected_file_identifier, source_name, source_file_name, rejection_reason,
                   rejected_at
            FROM quarantine.rejected_file
            WHERE resolution_status = 'OPEN'
            ORDER BY rejected_at
            """
        )
        file_rows = cursor.fetchall()
        cursor.execute(
            """
            SELECT failed_rule_name, source_name, count(*)
            FROM quarantine.rejected_record
            WHERE resolution_status = 'OPEN'
            GROUP BY failed_rule_name, source_name
            ORDER BY count(*) DESC
            """
        )
        record_rows = cursor.fetchall()

    print(f"Open rejected files: {len(file_rows)}")
    for identifier, source_name, file_name, reason, rejected_at in file_rows:
        print(f"  [{identifier}] {source_name}/{file_name}: {reason} ({rejected_at:%Y-%m-%d})")

    total_records = sum(int(count) for _, _, count in record_rows)
    print(f"Open rejected rows: {total_records}")
    for rule_name, source_name, count in record_rows:
        print(f"  {count:>6}  {source_name}  {rule_name}")


def _ignore_item(connection, identifier: int) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            UPDATE quarantine.rejected_file
            SET resolution_status = 'IGNORED', resolved_at = now()
            WHERE rejected_file_identifier = %s AND resolution_status = 'OPEN'
            """,
            (identifier,),
        )
        changed = cursor.rowcount
        if changed == 0:
            cursor.execute(
                """
                UPDATE quarantine.rejected_record
                SET resolution_status = 'IGNORED', resolved_at = now()
                WHERE rejected_record_identifier = %s AND resolution_status = 'OPEN'
                """,
                (identifier,),
            )
            changed = cursor.rowcount
    connection.commit()
    print(f"{'Marked' if changed else 'Found nothing to mark'} {identifier} as ignored.")


def main(argument_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tb_prioritisation.ingestion.quarantine",
        description="List what is waiting in quarantine, or mark an item as ignored.",
    )
    parser.add_argument("action", choices=["list", "ignore"])
    parser.add_argument("identifier", nargs="?", type=int, help="Item to ignore")
    arguments = parser.parse_args(argument_list)

    if arguments.action == "ignore" and arguments.identifier is None:
        print("An identifier is needed: ignore <identifier>", file=sys.stderr)
        return 2

    with open_connection() as connection:
        if arguments.action == "list":
            _list_open_items(connection)
        else:
            _ignore_item(connection, arguments.identifier)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
