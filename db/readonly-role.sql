-- A login for the API that can read the data and nothing else.
-- Run once as the main database user, then set its password with
--     \password edp_api
-- which asks for it without showing or logging it. Put the same value in .env
-- as API_DB_PASSWORD, with API_DB_USER=edp_api, and recreate the api container.
-- Safe to run again. Backups leave roles out, so run it again after a restore
-- into a new database.
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'edp_api') THEN
    CREATE ROLE edp_api LOGIN;
  END IF;
END $$;
ALTER ROLE edp_api NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 20;
ALTER ROLE edp_api SET default_transaction_read_only = on;
GRANT USAGE ON SCHEMA public TO edp_api;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO edp_api;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO edp_api;
