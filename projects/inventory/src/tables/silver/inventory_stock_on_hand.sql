-- Current stock and open purchase/transfer orders per location (store or DC) and product as
-- the source system keeps them. Used to reconcile the gold closing stock (quality-checks).
SELECT
  location_id,
  product_id,
  quantity,
  on_order,
  last_movement_date,
  updated_at
FROM ${catalog}.${bronze_schema}.inventory_stock_on_hand
