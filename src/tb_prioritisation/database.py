"""Getting a connection to the database.

The connection details come from the environment, so the same code runs from a developer's shell,
from the API container and from an Airflow task without any of them holding a password.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import psycopg


def database_url() -> str:
    """Return the connection string, from TB_DATABASE_URL or the standard PG* variables."""
    configured_url = os.environ.get("TB_DATABASE_URL")
    if configured_url:
        return configured_url

    host = os.environ.get("PGHOST", "localhost")
    port = os.environ.get("PGPORT", "5432")
    user = os.environ.get("PGUSER", "postgres")
    password = os.environ.get("PGPASSWORD", "")
    database_name = os.environ.get("PGDATABASE", "postgres")
    password_part = f":{password}" if password else ""
    return f"postgresql://{user}{password_part}@{host}:{port}/{database_name}"


@contextmanager
def open_connection(autocommit: bool = False):
    """Open a connection, closing it afterwards whether or not the work succeeded."""
    connection = psycopg.connect(database_url(), autocommit=autocommit)
    try:
        yield connection
    finally:
        connection.close()


def fetch_all_rows(connection, statement: str, parameters: tuple = ()) -> list[tuple]:
    with connection.cursor() as cursor:
        cursor.execute(statement, parameters)
        return cursor.fetchall()


def fetch_one_value(connection, statement: str, parameters: tuple = ()):
    with connection.cursor() as cursor:
        cursor.execute(statement, parameters)
        row = cursor.fetchone()
        return None if row is None else row[0]
