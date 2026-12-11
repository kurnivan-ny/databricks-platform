-- One row per points movement. points: + EARN, - REDEEM / EXPIRE / REVERSAL (a returned
-- purchase takes its points back). The balance of a member is the sum of their points.
SELECT
  entry_id,
  customer_id,
  txn_id,
  points,
  entry_type,
  business_date
FROM ${catalog}.${bronze_schema}.crm_loyalty_ledger
