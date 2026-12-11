CREATE TABLE IF NOT EXISTS operations.configuration_version (
    configuration_version_identifier serial PRIMARY KEY,
    configuration_hash text NOT NULL UNIQUE,
    configuration_yaml_text text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS operations.file_load_log (
    file_load_identifier bigserial PRIMARY KEY,
    source_name text NOT NULL,
    source_file_name text NOT NULL,
    file_checksum text NOT NULL,
    total_row_count integer NOT NULL DEFAULT 0,
    loaded_row_count integer NOT NULL DEFAULT 0,
    rejected_row_count integer NOT NULL DEFAULT 0,
    load_status text NOT NULL CHECK (load_status IN ('LOADED', 'PARTIALLY_LOADED', 'QUARANTINED')),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_name, source_file_name, file_checksum)
);

CREATE TABLE IF NOT EXISTS operations.load_watermark (
    source_name text PRIMARY KEY,
    latest_reporting_month_loaded date,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS operations.pipeline_run (
    pipeline_run_identifier bigserial PRIMARY KEY,
    airflow_run_identifier text,
    load_mode text CHECK (load_mode IN ('full', 'incremental')),
    reporting_month date,
    configuration_version_identifier integer
        REFERENCES operations.configuration_version (configuration_version_identifier),
    code_version text,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    run_status text NOT NULL DEFAULT 'RUNNING'
        CHECK (run_status IN ('RUNNING', 'PUBLISHED', 'FAILED', 'SKIPPED')),
    villages_scored_count integer,
    failure_message text
);

CREATE TABLE IF NOT EXISTS operations.data_quality_check_result (
    data_quality_check_result_identifier bigserial PRIMARY KEY,
    pipeline_run_identifier bigint NOT NULL REFERENCES operations.pipeline_run (pipeline_run_identifier),
    check_name text NOT NULL,
    checked_object text,
    severity text NOT NULL CHECK (severity IN ('ERROR', 'WARNING')),
    check_status text NOT NULL CHECK (check_status IN ('PASSED', 'FAILED')),
    observed_value numeric,
    threshold_value numeric,
    detail jsonb
);

CREATE TABLE IF NOT EXISTS operations.evaluation_metric (
    evaluation_metric_identifier bigserial PRIMARY KEY,
    pipeline_run_identifier bigint NOT NULL REFERENCES operations.pipeline_run (pipeline_run_identifier),
    metric_name text NOT NULL,
    metric_value numeric,
    detail jsonb
);

CREATE TABLE IF NOT EXISTS operations.task_duration (
    task_duration_identifier bigserial PRIMARY KEY,
    pipeline_run_identifier bigint NOT NULL REFERENCES operations.pipeline_run (pipeline_run_identifier),
    task_name text NOT NULL,
    duration_seconds numeric NOT NULL
);

-- Gold history is keyed by run: add the foreign keys now that pipeline_run exists.
DO $$
DECLARE
    gold_table text;
BEGIN
    FOREACH gold_table IN ARRAY ARRAY[
        'village_risk_score', 'village_risk_score_factor_detail', 'village_hotspot',
        'case_cluster_summary', 'case_cluster_village', 'current_published_run']
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conname = gold_table || '_pipeline_run_foreign_key'
        ) THEN
            EXECUTE format(
                'ALTER TABLE gold.%I ADD CONSTRAINT %I FOREIGN KEY (pipeline_run_identifier) '
                'REFERENCES operations.pipeline_run (pipeline_run_identifier)',
                gold_table, gold_table || '_pipeline_run_foreign_key');
        END IF;
    END LOOP;
END $$;
