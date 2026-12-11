#!/bin/bash
# Phase 3 acceptance check, end to end:
#   adds the row warning table, clears loaded data, regenerates with deliberately bad rows,
#   ingests, then ingests again to show that nothing changes the second time.
#
#   bash check_phase3.sh
set -e
cd "$(dirname "$0")"

if [ ! -f .env ]; then
    echo "No .env file. Copy .env.example to .env and put your password in it."
    exit 1
fi
source .venv/bin/activate
set -a; source .env; set +a

echo "=== 1. row warning table ==="
psql -q -f sql/09_row_warnings.sql
echo "done"

echo
echo "=== 2. clearing previously loaded data ==="
psql -q -f sql/reset_loaded_data.sql
echo "done"

echo
echo "=== 3. regenerating with bad rows ==="
python -m tools.data_generator --months 24 --seed 42 --end-month 2026-11 --inject-bad-rows \
    | tail -5

echo
echo "=== 4. ingesting ==="
python -m tb_prioritisation.ingestion.runner | head -25

echo
echo "=== 5. ingesting again: nothing should load ==="
python -m tb_prioritisation.ingestion.runner | head -3

echo
echo "=== 6. what the database now holds ==="
psql -q -v ON_ERROR_STOP=1 <<'SQL'
\pset border 2
SELECT 'villages' AS what, count(*) FROM silver.village
UNION ALL SELECT 'blocks', count(*) FROM silver.block
UNION ALL SELECT 'districts', count(*) FROM silver.district
UNION ALL SELECT 'health facilities', count(*) FROM silver.health_facility
UNION ALL SELECT 'monthly measures', count(*) FROM silver.village_measure_monthly
UNION ALL SELECT 'measures reported missing', count(*) FROM silver.village_measure_monthly WHERE measure_value IS NULL
UNION ALL SELECT 'tuberculosis cases', count(*) FROM silver.tuberculosis_case
UNION ALL SELECT 'cases with no village', count(*) FROM silver.tuberculosis_case WHERE village_identifier IS NULL;

\echo
\echo 'Files by load status:'
SELECT load_status, count(*) FROM operations.file_load_log GROUP BY load_status ORDER BY 1;

\echo
\echo 'Quarantined files:'
SELECT source_file_name, rejection_reason FROM quarantine.rejected_file ORDER BY rejected_at;

\echo
\echo 'Rejected rows by rule:'
SELECT failed_rule_name, count(*) FROM quarantine.rejected_record GROUP BY 1 ORDER BY 2 DESC;

\echo
\echo 'Row warnings by rule:'
SELECT rule_name, count(*) FROM operations.row_warning GROUP BY 1 ORDER BY 2 DESC;
SQL
