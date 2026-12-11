#!/bin/bash
# Runs once on first start of the database container, before the numbered files in sql/.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
    CREATE DATABASE airflow_metadata;
SQL
