-- TODO(new-project): additive measures for the metric view (no ratios here).
SELECT
  to_date(updated_at) AS business_date,
  COUNT(*) AS rows_changed
FROM ${catalog}.${silver_schema}.__PROJECT___todo_clean
GROUP BY to_date(updated_at)
