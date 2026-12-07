-- One row per stock movement from the source (insert-only there). Quantity is signed:
-- + into stock (OPENING, RECEIPT, RETURN), - out of stock (SALE).
SELECT
  movement_id,
  store_id,
  product_id,
  movement_type,
  quantity,
  business_date,
  source_ref,
  created_at
FROM ${catalog}.${bronze_schema}.inventory_stock_movements
