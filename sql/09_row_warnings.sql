-- Row-level warnings from section 10.3: the row loads, but the concern is kept.
-- Separate from quarantine.rejected_record, which holds rows that did not load at all.
CREATE TABLE IF NOT EXISTS operations.row_warning (
    row_warning_identifier bigserial PRIMARY KEY,
    file_load_identifier bigint,
    source_name text NOT NULL,
    source_file_name text NOT NULL,
    source_row_number integer,
    natural_key text,
    rule_name text NOT NULL,
    detail text,
    recorded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS row_warning_rule_name_index ON operations.row_warning (rule_name);

GRANT SELECT ON operations.row_warning TO application_reader;
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON operations.row_warning TO pipeline_writer;
GRANT USAGE, SELECT ON SEQUENCE operations.row_warning_row_warning_identifier_seq TO pipeline_writer;
