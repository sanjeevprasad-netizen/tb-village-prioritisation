-- Development convenience: forget every loaded file so the source drop folder can be re-ingested
-- from scratch. Does not touch silver.district, silver.block or silver.village, which are
-- reloaded from their own files.
--   psql -f sql/reset_loaded_data.sql
BEGIN;
TRUNCATE
    bronze.village_master_file_row,
    bronze.health_facility_file_row,
    bronze.village_measure_monthly_file_row,
    bronze.tuberculosis_case_file_row,
    silver.village_measure_monthly,
    silver.tuberculosis_case,
    silver.village_indicator_value,
    quarantine.rejected_record,
    quarantine.rejected_file,
    operations.row_warning,
    operations.file_load_log,
    operations.load_watermark
RESTART IDENTITY CASCADE;
COMMIT;
