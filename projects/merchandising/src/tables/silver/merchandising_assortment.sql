-- The range as the source keeps it today: one row per store and product.
-- A delisting is an update (is_listed = false, delisted_at = the day); a product listed
-- again gets is_listed = true and a new listed_from. The history of earlier changes is not
-- kept in the source, so gold rebuilds the month-end range from this one row.
SELECT
  store_id,
  product_id,
  COALESCE(is_listed, FALSE) AS is_listed,
  CAST(listed_from AS DATE) AS listed_from,
  CAST(delisted_at AS DATE) AS delisted_at,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_assortment
