-- Read-only lakehouse role, take two.
--
-- lakehouse_reader (V002) was created in the Neon console, and Neon makes every console role
-- a member of neon_superuser, which inherits pg_write_all_data and CREATEROLE: it could
-- write to every table. lakehouse_ro is created with SQL instead (docs/runbook.md, step done
-- once per Neon branch before this migration), so it has only the privileges granted here.
-- Databricks secret scopes neon-dev / neon-prod use lakehouse_ro; lakehouse_reader is
-- deleted in the Neon console.

GRANT USAGE ON SCHEMA pos TO lakehouse_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA pos TO lakehouse_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA pos GRANT SELECT ON TABLES TO lakehouse_ro;
