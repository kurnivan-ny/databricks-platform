-- Store audits per store, audit type and month (phase 13.7): the source holds one audit per store,
-- month and type, so a row is one audit; a month in which a store was not audited has no row.
--   audits          1 per audit (the denominator of the average score)
--   score_points    the audit score (0 to 100); average score = SUM(score_points) / SUM(audits)
--   checklist_items / failed_items   items checked and failed; failed item rate = failed / checked
--   below_target    1 when the score is below the placeholder target 80 (audits_below_target)
-- Stores only (hr.store_audits has no DC rows). Last year (*_py) = same store and type, same month
-- a year earlier.
SELECT
  a.audit_month AS month,
  a.store_id,
  s.region,
  a.audit_type,
  a.audit_date,
  CAST(1 AS BIGINT) AS audits,
  CAST(a.score AS BIGINT) AS score_points,
  CAST(a.checklist_items AS BIGINT) AS checklist_items,
  CAST(a.failed_items AS BIGINT) AS failed_items,
  CAST(CASE WHEN a.score < 80 THEN 1 ELSE 0 END AS BIGINT) AS below_target,
  a.audit_month = CAST(date_trunc('MONTH', b.latest_date) AS DATE) AS is_current_month
FROM ${catalog}.${silver_schema}.store_ops_store_audits AS a
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = a.store_id AND s.is_current
CROSS JOIN (SELECT MAX(work_date) AS latest_date FROM ${catalog}.${silver_schema}.store_ops_shifts) AS b
