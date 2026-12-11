-- pipeline_run_identifier foreign keys are added in 06_operations.sql,
-- because operations.pipeline_run does not exist yet.

CREATE TABLE IF NOT EXISTS gold.village_risk_score (
    pipeline_run_identifier bigint NOT NULL,
    village_identifier integer NOT NULL REFERENCES silver.village (village_identifier),
    reporting_month date NOT NULL,
    risk_score numeric(5,2) NOT NULL CHECK (risk_score BETWEEN 0 AND 100),
    risk_band text NOT NULL
        CHECK (risk_band IN ('LOW', 'MODERATE', 'HIGH', 'CRITICAL', 'INSUFFICIENT_DATA')),
    overall_rank integer,
    rank_within_district integer,
    data_coverage_fraction numeric(4,3) NOT NULL,
    has_stale_data boolean NOT NULL DEFAULT false,
    stale_indicator_codes text[] NOT NULL DEFAULT '{}',
    missing_indicator_codes text[] NOT NULL DEFAULT '{}',
    top_factors jsonb NOT NULL DEFAULT '[]'::jsonb,
    explanation_text text NOT NULL,
    oldest_data_date date,
    PRIMARY KEY (pipeline_run_identifier, village_identifier)
);

CREATE TABLE IF NOT EXISTS gold.village_risk_score_factor_detail (
    pipeline_run_identifier bigint NOT NULL,
    village_identifier integer NOT NULL REFERENCES silver.village (village_identifier),
    indicator_code text NOT NULL,
    raw_value numeric,
    smoothed_value numeric,
    risk_fraction numeric(5,4),
    weight numeric NOT NULL,
    contribution_points numeric,
    is_missing boolean NOT NULL DEFAULT false,
    is_stale boolean NOT NULL DEFAULT false,
    PRIMARY KEY (pipeline_run_identifier, village_identifier, indicator_code)
);

CREATE TABLE IF NOT EXISTS gold.village_hotspot (
    pipeline_run_identifier bigint NOT NULL,
    village_identifier integer NOT NULL REFERENCES silver.village (village_identifier),
    case_count_in_window integer NOT NULL,
    smoothed_case_rate_per_thousand numeric,
    getis_ord_gi_star_z_score numeric,
    permutation_p_value numeric,
    fdr_adjusted_p_value numeric,
    hotspot_classification text NOT NULL
        CHECK (hotspot_classification IN ('HOT_99', 'HOT_95', 'HOT_90',
                                          'COLD_99', 'COLD_95', 'COLD_90', 'NOT_SIGNIFICANT')),
    PRIMARY KEY (pipeline_run_identifier, village_identifier)
);

CREATE TABLE IF NOT EXISTS gold.case_cluster_summary (
    pipeline_run_identifier bigint NOT NULL,
    cluster_number integer NOT NULL,
    case_count integer NOT NULL,
    village_count integer NOT NULL,
    member_village_identifiers integer[] NOT NULL,
    centre_point geometry(Point, 4326) NOT NULL,
    earliest_notified_date date,
    latest_notified_date date,
    PRIMARY KEY (pipeline_run_identifier, cluster_number)
);

CREATE TABLE IF NOT EXISTS gold.case_cluster_village (
    pipeline_run_identifier bigint NOT NULL,
    cluster_number integer NOT NULL,
    village_identifier integer NOT NULL REFERENCES silver.village (village_identifier),
    case_count_in_village integer NOT NULL,
    PRIMARY KEY (pipeline_run_identifier, cluster_number, village_identifier)
);

CREATE TABLE IF NOT EXISTS gold.current_published_run (
    single_row_lock integer PRIMARY KEY CHECK (single_row_lock = 1),
    pipeline_run_identifier bigint NOT NULL,
    published_at timestamptz NOT NULL DEFAULT now()
);
