-- One row per supplier with its quoted lead time (reliability is a simulator knob, not loaded).
SELECT
  supplier_id,
  supplier_name,
  lead_time_days
FROM ${catalog}.${bronze_schema}.core_mdm_suppliers
