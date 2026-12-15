-- Till exceptions per store, business day, employee (the cashier on the void) and void type
-- (phase 13.2): the loss-prevention view. Void rows only; the receipts to compare with are in
-- fct_sales_void_day (receipts are not attributed to cashiers). A few cashiers are outliers on
-- purpose in the simulated data: rank them by voids per active day against their store's peers.
--   employee_id : hr.employees key (a pseudonymous id, no name).
SELECT
  v.store_id,
  v.business_date,
  CAST(DATE_TRUNC('MONTH', v.business_date) AS DATE) AS month,
  s.region,
  v.employee_id,
  v.void_type,
  COUNT(*) AS voids,
  SUM(v.amount) AS void_amount
FROM ${catalog}.${silver_schema}.sales_voids AS v
JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = v.store_id AND s.is_current
GROUP BY v.store_id, v.business_date, s.region, v.employee_id, v.void_type
