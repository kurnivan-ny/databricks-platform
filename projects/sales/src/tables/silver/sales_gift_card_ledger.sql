-- Gift card ledger (insert-only). amount is signed: ISSUE > 0, REDEEM and EXPIRE < 0, ADJUST
-- either. txn_id: the receipt redeemed against, or the refund receipt a STORE_CREDIT card was
-- issued for.
SELECT
  entry_id,
  card_id,
  entry_date,
  entry_type,
  amount,
  txn_id
FROM ${catalog}.${bronze_schema}.sales_pos_gift_card_ledger
