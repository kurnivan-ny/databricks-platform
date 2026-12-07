-- Current stock per store and product as the source system keeps it. Used to reconcile
-- the gold closing stock (quality-checks).
SELECT
  store_id,
  product_id,
  quantity,
  last_movement_date,
  updated_at
FROM ${catalog}.${bronze_schema}.inventory_stock_on_hand
