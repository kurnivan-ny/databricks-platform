-- One-time Unity Catalog setup (run once in the Databricks SQL editor).
-- PROD workspace: the catalog `prod` already exists. (DEV is its own workspace: its schemas
-- come from scripts/setup_dev_workspace.sh.) Schemas are shared by all projects, so
-- they are created here rather than by any single project bundle (a bundle destroy must
-- never drop a schema another project uses).

CREATE SCHEMA IF NOT EXISTS prod.bronze COMMENT 'Raw copies of the source systems (all projects).';
CREATE SCHEMA IF NOT EXISTS prod.silver COMMENT 'Cleaned, conformed data (all projects).';
CREATE SCHEMA IF NOT EXISTS prod.gold   COMMENT 'Business measures and metric views (all projects).';
CREATE SCHEMA IF NOT EXISTS prod.semantic COMMENT 'Metric views only; business users are granted this schema.';
CREATE SCHEMA IF NOT EXISTS prod.ops    COMMENT 'Platform operations: ingestion runs, watermarks, schema changes, data quality.';
CREATE SCHEMA IF NOT EXISTS prod.governance COMMENT 'Access control: ABAC access table and policy functions (owner only).';

-- Check:
SHOW SCHEMAS IN prod;
