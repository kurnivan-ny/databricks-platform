-- One row per stock movement from the source (insert-only there), at a store or a DC.
-- Quantity is signed: + into stock (OPENING, RECEIPT, DC_RECEIPT, RETURN), - out of stock
-- (SALE, DC_ISSUE, SHRINK, DAMAGE, SCRAP = expired goods thrown away); COUNT_ADJ has either sign. SALE and RETURN are one row
-- per location, product and day.
-- location_type: STORE when the location is a store of core's gold.dim_store, otherwise DC.
-- Store KPIs read STORE rows only; DC stock analytics come with the SCM domain.
SELECT
  m.movement_id,
  m.location_id,
  CASE WHEN s.store_id IS NOT NULL AND NOT s.is_virtual THEN 'STORE' ELSE 'DC' END AS location_type,
  m.product_id,
  m.movement_type,
  m.quantity,
  m.business_date,
  m.source_ref,
  m.created_at
FROM ${catalog}.${bronze_schema}.inventory_stock_movements AS m
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = m.location_id AND s.is_current
