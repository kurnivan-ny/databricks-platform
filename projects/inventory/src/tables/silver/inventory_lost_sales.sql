-- Demand that could not be served because stock was 0: lost units per selling store,
-- product and day. store_id is the selling store: an online order shipped from a DC books to
-- the virtual online store S900 (the lost units of such orders are not store stockouts).
SELECT
  store_id,
  product_id,
  business_date,
  lost_units,
  created_at
FROM ${catalog}.${bronze_schema}.inventory_lost_sales
