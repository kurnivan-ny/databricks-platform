-- Phase 12.1: read access of the lakehouse role to the tables added in V010-V015.
-- V009 sets default privileges, but they only cover tables created by the role that ran it;
-- grant explicitly so it works whatever the owner. Skipped (with a warning) where the role
-- does not exist, like V009.
DO $$
DECLARE s text;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lakehouse_ro') THEN
    FOREACH s IN ARRAY ARRAY['pos', 'mdm', 'merch', 'crm', 'inventory', 'scm', 'hr', 'finance'] LOOP
      EXECUTE format('GRANT USAGE ON SCHEMA %I TO lakehouse_ro', s);
      EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO lakehouse_ro', s);
    END LOOP;
  ELSE
    RAISE WARNING 'role lakehouse_ro does not exist: no grants applied';
  END IF;
END
$$;
