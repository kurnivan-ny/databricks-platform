-- One row per store audit: store, month and audit type. score = 100 x passed checklist items /
-- checklist items (0 to 100). audit_month is the first day of the month the audit belongs to.
SELECT
  store_id,
  CAST(audit_month AS DATE) AS audit_month,
  audit_type,
  CAST(audit_date AS DATE) AS audit_date,
  CAST(checklist_items AS INT) AS checklist_items,
  CAST(failed_items AS INT) AS failed_items,
  CAST(score AS INT) AS score
FROM ${catalog}.${bronze_schema}.store_ops_store_audits
