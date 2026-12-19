-- Gift cards and store credit, one row per card (status moves ACTIVE -> REDEEMED or EXPIRED).
SELECT
  card_id,
  issued_at,
  issuing_store_id,
  issuing_channel,
  card_type,
  initial_value,
  expiry_date,
  status
FROM ${catalog}.${bronze_schema}.sales_pos_gift_cards
