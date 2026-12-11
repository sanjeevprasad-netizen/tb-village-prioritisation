CREATE TABLE IF NOT EXISTS silver.district (
    district_identifier serial PRIMARY KEY,
    district_code text NOT NULL UNIQUE,
    district_name text NOT NULL,
    state_name text NOT NULL,
    boundary_polygon geometry(MultiPolygon, 4326) NOT NULL
);

CREATE TABLE IF NOT EXISTS silver.block (
    block_identifier serial PRIMARY KEY,
    block_code text NOT NULL UNIQUE,
    block_name text NOT NULL,
    district_identifier integer NOT NULL REFERENCES silver.district (district_identifier),
    boundary_polygon geometry(MultiPolygon, 4326) NOT NULL
);

CREATE TABLE IF NOT EXISTS silver.village (
    village_identifier serial PRIMARY KEY,
    village_code text NOT NULL UNIQUE,
    village_name text NOT NULL,
    block_identifier integer NOT NULL REFERENCES silver.block (block_identifier),
    population integer NOT NULL CHECK (population > 0),
    household_count integer,
    scheduled_tribe_population_percentage numeric(5,2),
    scheduled_caste_population_percentage numeric(5,2),
    population_is_estimated boolean NOT NULL DEFAULT false,
    centre_point geometry(Point, 4326) NOT NULL,
    boundary_polygon geometry(MultiPolygon, 4326) NOT NULL,
    boundary_source text CHECK (boundary_source IN ('official', 'voronoi'))
);
CREATE INDEX IF NOT EXISTS village_centre_point_index ON silver.village USING gist (centre_point);
CREATE INDEX IF NOT EXISTS village_boundary_polygon_index ON silver.village USING gist (boundary_polygon);

CREATE TABLE IF NOT EXISTS silver.health_facility (
    health_facility_identifier serial PRIMARY KEY,
    facility_name text,
    facility_type text,
    openstreetmap_identifier bigint UNIQUE,
    location_point geometry(Point, 4326) NOT NULL,
    file_load_identifier bigint,
    loaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS health_facility_location_point_index
    ON silver.health_facility USING gist (location_point);

CREATE TABLE IF NOT EXISTS silver.village_measure_monthly (
    village_identifier integer NOT NULL REFERENCES silver.village (village_identifier),
    measure_code text NOT NULL,
    reporting_month date NOT NULL,
    measure_value numeric,                      -- null: reported as missing
    as_of_date date NOT NULL,
    file_load_identifier bigint,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (village_identifier, measure_code, reporting_month)
);

CREATE TABLE IF NOT EXISTS silver.tuberculosis_case (
    case_identifier uuid PRIMARY KEY,
    village_identifier integer NOT NULL REFERENCES silver.village (village_identifier),
    location_point geometry(Point, 4326) NOT NULL,
    notified_date date NOT NULL,
    reporting_month date NOT NULL,
    file_load_identifier bigint
);
CREATE INDEX IF NOT EXISTS tuberculosis_case_location_point_index
    ON silver.tuberculosis_case USING gist (location_point);
CREATE INDEX IF NOT EXISTS tuberculosis_case_reporting_month_index
    ON silver.tuberculosis_case (reporting_month);

CREATE TABLE IF NOT EXISTS silver.village_indicator_value (
    reporting_month date NOT NULL,
    village_identifier integer NOT NULL REFERENCES silver.village (village_identifier),
    indicator_code text NOT NULL,
    numerator numeric,
    denominator numeric,
    raw_value numeric,
    block_reference_value numeric,
    smoothed_value numeric,
    months_with_data integer,
    latest_as_of_date date,
    is_missing boolean NOT NULL DEFAULT false,
    PRIMARY KEY (reporting_month, village_identifier, indicator_code)
);
