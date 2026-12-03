-- The lakehouse reads Neon as lakehouse_reader (Databricks secret scopes neon-dev / neon-prod):
-- read-only on the pos schema, including tables added by later migrations.
-- The role is created once in the Neon console (see docs/runbook.md).

GRANT USAGE ON SCHEMA pos TO lakehouse_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA pos TO lakehouse_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA pos GRANT SELECT ON TABLES TO lakehouse_reader;
