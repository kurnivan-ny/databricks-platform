-- One row per promoted product and store. store_id empty = the promotion runs in every store.
SELECT
  item_id,
  promo_id,
  product_id,
  store_id,
  created_at
FROM ${catalog}.${bronze_schema}.merchandising_promotion_items
