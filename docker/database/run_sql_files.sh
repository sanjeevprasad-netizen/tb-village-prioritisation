#!/bin/bash
# Runs the numbered schema files in order (the image only auto-runs files at the top level).
# The glob is deliberately restricted to NN_*.sql: sql/ also holds development helpers such as
# reset_loaded_data.sql, which truncates loaded data and must never run as part of setup.
set -e
shopt -s nullglob
sql_files=(/docker-entrypoint-initdb.d/sql/[0-9][0-9]_*.sql)
if [ ${#sql_files[@]} -eq 0 ]; then
    echo "No schema files found in /docker-entrypoint-initdb.d/sql - is the sql/ directory mounted?" >&2
    exit 1
fi
for sql_file in "${sql_files[@]}"; do
    echo "Running $sql_file"
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f "$sql_file"
done
