-- One row per store from the master data (bronze merges changed rows of mdm.stores).
-- Soft-deleted stores stay: their sales history still belongs to them; is_deleted flags them.
-- is_virtual marks the online store S900 (no shelf, no door counter): never a physical
-- store, never comparable. selling_area_m2 and open_date may be empty for it.
SELECT
  store_id,
  store_name,
  region,
  city,
  selling_area_m2,
  open_date,
  dc_id,
  COALESCE(is_virtual, FALSE) AS is_virtual,
  is_deleted
FROM ${catalog}.${bronze_schema}.core_mdm_stores
