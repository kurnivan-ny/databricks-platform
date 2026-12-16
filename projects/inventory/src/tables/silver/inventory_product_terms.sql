-- Purchase type per product, versioned: OUTRIGHT (the retailer owns the stock) or CONSIGNMENT
-- (the supplier owns it until it is sold). valid_to is empty on the current row. Ingested from
-- the Neon schema merch by inventory itself (a small table), so inventory does not depend on the
-- merchandising job, which runs after it.
SELECT
  product_id,
  purchase_type,
  CAST(valid_from AS DATE) AS valid_from,
  CAST(valid_to AS DATE) AS valid_to,
  updated_at
FROM ${catalog}.${bronze_schema}.inventory_product_terms
