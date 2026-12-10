-- Read-only lakehouse role. lakehouse_ro is created with SQL once per Neon branch
-- (docs/runbook.md) so it has only the privileges granted here. Where the role does not
-- exist (a local test database) the grants are skipped with a warning.
DO $$
DECLARE s text;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lakehouse_ro') THEN
    FOREACH s IN ARRAY ARRAY['pos', 'mdm', 'merch', 'crm', 'inventory', 'scm', 'hr', 'finance'] LOOP
      EXECUTE format('GRANT USAGE ON SCHEMA %I TO lakehouse_ro', s);
      EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO lakehouse_ro', s);
      EXECUTE format(
        'ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT SELECT ON TABLES TO lakehouse_ro', s);
    END LOOP;
  ELSE
    RAISE WARNING 'role lakehouse_ro does not exist: no grants applied';
  END IF;
END
$$;
