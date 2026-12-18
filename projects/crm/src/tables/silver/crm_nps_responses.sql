-- One row per NPS survey answer (0-10 score) on a sales receipt. customer_id is NULL for an
-- anonymous respondent. A response without a store (online order not fulfilled by a store)
-- books to the virtual store S900, as online sales do.
SELECT
  response_id,
  CAST(response_date AS DATE) AS response_date,
  COALESCE(store_id, 'S900') AS store_id,
  channel,
  txn_id,
  customer_id,
  CAST(score AS INT) AS score
FROM ${catalog}.${bronze_schema}.crm_nps_responses
