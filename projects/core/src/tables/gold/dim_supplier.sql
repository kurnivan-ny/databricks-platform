-- Supplier dimension for every domain (core owns it). Current state only.
SELECT
  supplier_id,
  supplier_name,
  lead_time_days
FROM ${catalog}.${silver_schema}.core_suppliers
