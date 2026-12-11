-- Development passwords. Replace before any real deployment (no authentication is in scope).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'application_reader') THEN
        CREATE ROLE application_reader LOGIN PASSWORD 'application_reader_password';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pipeline_writer') THEN
        CREATE ROLE pipeline_writer LOGIN PASSWORD 'pipeline_writer_password';
    END IF;
END $$;

GRANT USAGE ON SCHEMA silver, gold, quarantine, operations TO application_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO application_reader;
GRANT SELECT ON silver.district, silver.block, silver.village TO application_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA operations TO application_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA quarantine TO application_reader;

GRANT USAGE ON SCHEMA bronze, silver, gold, quarantine, operations TO pipeline_writer;
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA
    bronze, silver, gold, quarantine, operations TO pipeline_writer;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA
    bronze, silver, gold, quarantine, operations TO pipeline_writer;
-- The pipeline must never truncate history; enforce by convention and tests (spec section 9).
