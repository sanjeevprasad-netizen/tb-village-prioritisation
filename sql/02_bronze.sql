-- Bronze: data exactly as received. Every file column is stored as text.
CREATE TABLE IF NOT EXISTS bronze.village_master_file_row (
    bronze_row_identifier bigserial PRIMARY KEY,
    file_load_identifier bigint,
    source_file_name text,
    source_row_number integer,
    received_at timestamptz NOT NULL DEFAULT now(),
    village_code text,
    village_name text,
    block_code text,
    block_name text,
    district_code text,
    district_name text,
    state_name text,
    population text,
    household_count text,
    scheduled_tribe_population_percentage text,
    scheduled_caste_population_percentage text,
    population_is_estimated text,
    latitude text,
    longitude text,
    boundary_source text
);

CREATE TABLE IF NOT EXISTS bronze.health_facility_file_row (
    bronze_row_identifier bigserial PRIMARY KEY,
    file_load_identifier bigint,
    source_file_name text,
    source_row_number integer,
    received_at timestamptz NOT NULL DEFAULT now(),
    facility_name text,
    facility_type text,
    openstreetmap_identifier text,
    latitude text,
    longitude text
);

CREATE TABLE IF NOT EXISTS bronze.village_measure_monthly_file_row (
    bronze_row_identifier bigserial PRIMARY KEY,
    file_load_identifier bigint,
    source_file_name text,
    source_row_number integer,
    received_at timestamptz NOT NULL DEFAULT now(),
    village_code text,
    reporting_month text,
    measure_code text,
    measure_value text,
    as_of_date text
);

CREATE TABLE IF NOT EXISTS bronze.tuberculosis_case_file_row (
    bronze_row_identifier bigserial PRIMARY KEY,
    file_load_identifier bigint,
    source_file_name text,
    source_row_number integer,
    received_at timestamptz NOT NULL DEFAULT now(),
    case_identifier text,
    notified_date text,
    latitude text,
    longitude text
);

CREATE INDEX IF NOT EXISTS bronze_village_measure_file_load_index
    ON bronze.village_measure_monthly_file_row (file_load_identifier);
CREATE INDEX IF NOT EXISTS bronze_tuberculosis_case_file_load_index
    ON bronze.tuberculosis_case_file_row (file_load_identifier);
