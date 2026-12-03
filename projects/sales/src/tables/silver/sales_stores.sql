-- One row per store from the POS master data (bronze is a full snapshot of pos.stores).
-- Soft-deleted stores stay: their sales history still belongs to them; is_deleted flags them.
SELECT
  store_id,
  store_name,
  region,
  city,
  selling_area_m2,
  open_date,
  is_deleted
FROM ${catalog}.${bronze_schema}.sales_pos_stores
