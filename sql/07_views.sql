CREATE OR REPLACE VIEW gold.village_followup_list AS
SELECT
    score.pipeline_run_identifier,
    published.published_at,
    score.reporting_month,
    village.village_identifier,
    village.village_code,
    village.village_name,
    block.block_identifier,
    block.block_name,
    district.district_identifier,
    district.district_name,
    village.population,
    score.risk_score,
    score.risk_band,
    score.overall_rank,
    score.rank_within_district,
    score.data_coverage_fraction,
    score.has_stale_data,
    score.stale_indicator_codes,
    score.missing_indicator_codes,
    score.top_factors,
    score.explanation_text,
    score.oldest_data_date,
    COALESCE(hotspot.hotspot_classification, 'NOT_SIGNIFICANT') AS hotspot_classification,
    EXISTS (
        SELECT 1 FROM gold.case_cluster_village cluster_member
        WHERE cluster_member.pipeline_run_identifier = score.pipeline_run_identifier
          AND cluster_member.village_identifier = score.village_identifier
    ) AS is_in_case_cluster
FROM gold.current_published_run AS published
JOIN gold.village_risk_score AS score
    ON score.pipeline_run_identifier = published.pipeline_run_identifier
JOIN silver.village AS village ON village.village_identifier = score.village_identifier
JOIN silver.block AS block ON block.block_identifier = village.block_identifier
JOIN silver.district AS district ON district.district_identifier = block.district_identifier
LEFT JOIN gold.village_hotspot AS hotspot
    ON hotspot.pipeline_run_identifier = score.pipeline_run_identifier
   AND hotspot.village_identifier = score.village_identifier
ORDER BY score.overall_rank ASC NULLS LAST, village.village_name ASC;
