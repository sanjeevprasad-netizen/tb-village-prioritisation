#!/bin/bash
# Applies sql/01..08 to the Postgres server named by the PG* environment variables (no Docker needed).
# Needs PostGIS installed on that server (CREATE EXTENSION postgis).
# Usage: set -a; source .env; set +a; ./sql/apply_all.sh
set -e
cd "$(dirname "$0")"
for sql_file in 0*.sql; do
    echo "Running $sql_file"
    psql -v ON_ERROR_STOP=1 -f "$sql_file"
done
