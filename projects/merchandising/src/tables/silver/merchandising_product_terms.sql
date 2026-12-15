-- Purchase type per product, versioned: OUTRIGHT (retailer owns the stock) or CONSIGNMENT
-- (supplier owns it until sold; no markdown rafaksi). valid_to is empty on the current row.
SELECT
  product_id,
  purchase_type,
  CAST(commission_pct AS DECIMAL(5, 2)) AS commission_pct,
  CAST(valid_from AS DATE) AS valid_from,
  CAST(valid_to AS DATE) AS valid_to,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_product_terms
