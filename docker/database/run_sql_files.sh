#!/bin/bash
# Runs the numbered SQL files in order (the image only auto-runs files at the top level).
set -e
for sql_file in /docker-entrypoint-initdb.d/sql/*.sql; do
    echo "Running $sql_file"
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f "$sql_file"
done
