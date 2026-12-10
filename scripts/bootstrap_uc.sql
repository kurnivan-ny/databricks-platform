-- One-time Unity Catalog setup (run once in the Databricks SQL editor).
-- The catalogs `dev` and `prod` already exist. Schemas are shared by all projects, so
-- they are created here rather than by any single project bundle (a bundle destroy must
-- never drop a schema another project uses).

CREATE SCHEMA IF NOT EXISTS dev.bronze COMMENT 'Raw copies of the source systems (all projects).';
CREATE SCHEMA IF NOT EXISTS dev.silver COMMENT 'Cleaned, conformed data (all projects).';
CREATE SCHEMA IF NOT EXISTS dev.gold   COMMENT 'Business measures and metric views (all projects).';
CREATE SCHEMA IF NOT EXISTS dev.semantic COMMENT 'Metric views only; business users are granted this schema.';
CREATE SCHEMA IF NOT EXISTS dev.ops    COMMENT 'Platform operations: ingestion runs, watermarks, schema changes, data quality.';
CREATE SCHEMA IF NOT EXISTS dev.governance COMMENT 'Access control: ABAC access table and policy functions (owner only).';

CREATE SCHEMA IF NOT EXISTS prod.bronze COMMENT 'Raw copies of the source systems (all projects).';
CREATE SCHEMA IF NOT EXISTS prod.silver COMMENT 'Cleaned, conformed data (all projects).';
CREATE SCHEMA IF NOT EXISTS prod.gold   COMMENT 'Business measures and metric views (all projects).';
CREATE SCHEMA IF NOT EXISTS prod.semantic COMMENT 'Metric views only; business users are granted this schema.';
CREATE SCHEMA IF NOT EXISTS prod.ops    COMMENT 'Platform operations: ingestion runs, watermarks, schema changes, data quality.';
CREATE SCHEMA IF NOT EXISTS prod.governance COMMENT 'Access control: ABAC access table and policy functions (owner only).';

-- Check:
SHOW SCHEMAS IN dev;
SHOW SCHEMAS IN prod;
