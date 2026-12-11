-- Rejected files are stored in the database (file_content), not in a data/quarantine folder.
CREATE TABLE IF NOT EXISTS quarantine.rejected_file (
    rejected_file_identifier bigserial PRIMARY KEY,
    source_name text NOT NULL,
    source_file_name text NOT NULL,
    file_checksum text NOT NULL,
    rejection_reason text NOT NULL,
    file_content bytea,
    rejected_at timestamptz NOT NULL DEFAULT now(),
    resolution_status text NOT NULL DEFAULT 'OPEN'
        CHECK (resolution_status IN ('OPEN', 'FIXED', 'IGNORED')),
    resolved_at timestamptz
);

CREATE TABLE IF NOT EXISTS quarantine.rejected_record (
    rejected_record_identifier bigserial PRIMARY KEY,
    file_load_identifier bigint,
    source_name text NOT NULL,
    source_file_name text NOT NULL,
    source_row_number integer,
    natural_key text,
    original_row jsonb NOT NULL,
    failed_rule_name text NOT NULL,
    failure_detail text,
    rejected_at timestamptz NOT NULL DEFAULT now(),
    resolution_status text NOT NULL DEFAULT 'OPEN'
        CHECK (resolution_status IN ('OPEN', 'FIXED', 'IGNORED')),
    resolved_at timestamptz,
    resolved_by_file_load_identifier bigint
);
CREATE INDEX IF NOT EXISTS rejected_record_open_lookup_index
    ON quarantine.rejected_record (source_name, natural_key)
    WHERE resolution_status = 'OPEN';
