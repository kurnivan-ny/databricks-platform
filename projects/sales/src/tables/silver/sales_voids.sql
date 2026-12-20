-- Till exceptions: one row per void (insert-only in the source). amount is 0 for NO_SALE.
SELECT
  void_id,
  store_id,
  business_date,
  void_ts,
  void_type,
  employee_id,
  product_id,
  amount
FROM ${catalog}.${bronze_schema}.sales_pos_voids
