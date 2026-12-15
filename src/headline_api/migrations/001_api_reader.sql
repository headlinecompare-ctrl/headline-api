-- The API's database role. It logs in with IAM auth tokens (rds_iam), so no password
-- exists, and it can only READ: the collector's captures (public) and the analyzer's
-- results (analysis). Every session is read-only and stops any statement after 10 s,
-- whatever the application asks for, so no API request can write or hog the database.
DO $$
BEGIN
    IF to_regclass('analysis.texts') IS NULL THEN
        RAISE EXCEPTION 'analysis.texts is missing: deploy headline-analyzer (and its '
                        'migrations) before headline-api';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'api_reader') THEN
        CREATE ROLE api_reader LOGIN;
    END IF;
    -- rds_iam exists only on RDS; skipping it keeps the migration runnable on plain
    -- PostgreSQL (CI, laptops).
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'rds_iam') THEN
        GRANT rds_iam TO api_reader;
    END IF;
END
$$;

ALTER ROLE api_reader SET default_transaction_read_only = on;
ALTER ROLE api_reader SET statement_timeout = '10s';
ALTER ROLE api_reader SET idle_in_transaction_session_timeout = '30s';

GRANT USAGE ON SCHEMA public, analysis TO api_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO api_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA analysis TO api_reader;
-- Tables that later collector/analyzer migrations create (they run as the same master
-- user) are readable too, without another API migration.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO api_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA analysis GRANT SELECT ON TABLES TO api_reader;
