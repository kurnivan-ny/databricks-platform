-- Open-to-buy and promotion halo per category and month (chain level: no store, no region).
--   * Open-to-buy (OTB): otb_budget_cost = the month's budget at cost from the plan (silver
--     merchandising_otb_plan). committed_cost = the purchase-order lines placed in the month
--     (po_qty x the product's unit cost, gold.fct_scm_inbound_day by PO day) and received_cost =
--     the quantity received on those lines x unit cost (lines goods-received so far). Consignment
--     products carry no cost exposure and are left out. Unit cost is the current cost (as in the
--     simulator's plan). Remaining OTB = budget - committed; both are confidential.
--   * Halo and cannibalisation: for each store and category, other_units_promo = units of the
--     products NOT on promotion on days when the category has a promoted product in the store
--     (a product-day with promoted units); other_units_baseline = the same number of days at the
--     store's usual units of non-promoted products per day on days without any promotion in the
--     category, over the month and its two neighbours. Actual above baseline = halo, below =
--     cannibalisation. Store-category-months without promotion days or without plain days in the
--     window are left out of both columns. A plain comparison of days: it knows nothing about
--     weekday or season.
-- Spine: every category-month with a budget, purchase orders or promotion days.
-- *_py (last year, same category, same month) are added by the table builder.
WITH latest AS (
  SELECT MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
consignment AS (
  SELECT DISTINCT product_id
  FROM ${catalog}.${silver_schema}.merchandising_product_terms
  WHERE valid_to IS NULL AND purchase_type = 'CONSIGNMENT'
),
purchases AS (
  SELECT
    i.month,
    p.category,
    SUM(i.po_qty * p.unit_cost) AS committed_cost,
    SUM(i.received_qty * p.unit_cost) AS received_cost
  FROM ${catalog}.${gold_schema}.fct_scm_inbound_day AS i
  JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = i.product_id AND p.is_current
  LEFT JOIN consignment AS c ON c.product_id = i.product_id
  WHERE c.product_id IS NULL
  GROUP BY i.month, p.category
),
store_category_day AS (
  SELECT
    d.month,
    d.store_id,
    p.category,
    d.business_date,
    SUM(CASE WHEN d.promo_id IS NULL THEN d.units_sold ELSE 0 END) AS other_units,
    MAX(CASE WHEN d.promo_id IS NOT NULL THEN 1 ELSE 0 END) AS has_promo
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day AS d
  JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = d.product_id AND p.is_current
  GROUP BY d.month, d.store_id, p.category, d.business_date
),
store_category_month AS (
  SELECT
    month,
    store_id,
    category,
    SUM(CASE WHEN has_promo = 1 THEN 1 ELSE 0 END) AS promo_days,
    SUM(CASE WHEN has_promo = 1 THEN other_units ELSE 0 END) AS other_units_promo,
    SUM(CASE WHEN has_promo = 0 THEN 1 ELSE 0 END) AS plain_days,
    SUM(CASE WHEN has_promo = 0 THEN other_units ELSE 0 END) AS plain_units
  FROM store_category_day
  GROUP BY month, store_id, category
),
halo AS (
  SELECT
    m.month,
    m.category,
    SUM(m.other_units_promo) AS other_units_promo,
    SUM(m.promo_days * w.plain_units / w.plain_days) AS other_units_baseline
  FROM store_category_month AS m
  JOIN (
    SELECT
      a.month, a.store_id, a.category,
      SUM(b.plain_days) AS plain_days, SUM(b.plain_units) AS plain_units
    FROM store_category_month AS a
    JOIN store_category_month AS b
      ON b.store_id = a.store_id AND b.category = a.category
     AND b.month BETWEEN add_months(a.month, -1) AND add_months(a.month, 1)
    GROUP BY a.month, a.store_id, a.category
  ) AS w
    ON w.month = m.month AND w.store_id = m.store_id AND w.category = m.category
  WHERE m.promo_days > 0 AND w.plain_days > 0
  GROUP BY m.month, m.category
),
spine AS (
  SELECT plan_month AS month, category FROM ${catalog}.${silver_schema}.merchandising_otb_plan
  UNION
  SELECT month, category FROM purchases
  UNION
  SELECT month, category FROM halo
)
SELECT
  k.month,
  k.category,
  CAST(COALESCE(o.otb_budget_cost, 0) AS DECIMAL(18, 2)) AS otb_budget_cost,
  CAST(COALESCE(u.committed_cost, 0) AS DECIMAL(18, 2)) AS committed_cost,
  CAST(COALESCE(u.received_cost, 0) AS DECIMAL(18, 2)) AS received_cost,
  CAST(COALESCE(h.other_units_promo, 0) AS BIGINT) AS other_units_promo,
  CAST(COALESCE(h.other_units_baseline, 0) AS DECIMAL(18, 2)) AS other_units_baseline,
  o.otb_budget_cost IS NOT NULL AS has_budget,
  k.month = DATE_TRUNC('MONTH', l.latest_date) AS is_current_month
FROM spine AS k
CROSS JOIN latest AS l
LEFT JOIN ${catalog}.${silver_schema}.merchandising_otb_plan AS o
  ON o.plan_month = k.month AND o.category = k.category
LEFT JOIN purchases AS u ON u.month = k.month AND u.category = k.category
LEFT JOIN halo AS h ON h.month = k.month AND h.category = k.category
