-- One row per cycle count line (store, product, count date): the quantity the system showed
-- and the quantity counted. difference = counted - system (negative = units missing); a
-- difference is booked as a COUNT_ADJ movement with source_ref = count_id.
-- location_type: STORE when the location is a physical store of core's gold.dim_store.
SELECT
  c.count_id,
  c.location_id,
  CASE WHEN s.store_id IS NOT NULL AND NOT s.is_virtual THEN 'STORE' ELSE 'DC' END AS location_type,
  c.product_id,
  c.count_date,
  c.system_qty,
  c.counted_qty,
  c.counted_qty - c.system_qty AS difference,
  c.created_at
FROM ${catalog}.${bronze_schema}.inventory_stock_counts AS c
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = c.location_id AND s.is_current
