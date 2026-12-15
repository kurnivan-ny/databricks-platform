-- Rafaksi (supplier compensation for price adjustments) per month, supplier and claim item:
-- what the supplier owes (entitlement) next to what was claimed, approved and settled.
--   * Grain: month x supplier x claim type x item. The item is a promotion (PROMO: promo_id) or a
--     product in clearance (MARKDOWN: product_id). The month is the month the claim covers.
--     Price level only: no store or region.
--   * PROMO entitlement: the supplier funding of the promotion. The store part is reused from
--     fct_merchandising_promo_product_day (promo_funding = promo discounts x funding_pct); the
--     online part (online_entitlement_amount) applies the same rule to the ONLINE rows of
--     fct_sales_product_day, on the calendar promotion that covers the product (deepest
--     discount, then the lowest id), because suppliers fund online sales on promotion too.
--   * MARKDOWN entitlement: (list price - markdown price) x units sold net of returns, all
--     channels, x the supplier's MARKDOWN support_pct valid on the day (silver rafaksi_terms).
--     Consignment products get none (the supplier sets the price): their markdown value stays in
--     adjustment_amount, the entitlement is 0. The list and markdown prices come from
--     fct_merchandising_price_change.
--   * adjustment_amount = the price adjustment itself (promo discounts, markdown value): the
--     cost before rafaksi. Net cost after rafaksi = adjustment_amount - settled_amount.
--   * Supplier of a product = the supplier of its current brand (core dim_product, dim_brand).
--   * Claims (silver supplier_claims) are summed per the same key. approved_amount counts
--     approved and settled claims (a rejected claim is approved with 0), rejected_amount is the
--     claimed value of rejected claims, outstanding_amount what the supplier still owes
--     (claimed while under review, approved once approved), short_paid_amount what a settled
--     claim was paid below its approval.
--   * claim_window_closed: suppliers submit by the 8th of the next month; from the 10th the
--     month's claims are due. Only then are due_entitlement_amount and unclaimed_amount (leakage
--     = entitlement - claimed) filled; before that the entitlement is only waiting to be claimed.
-- *_py (last year) lives on fct_merchandising_rafaksi_month; promotions do not repeat.
WITH latest AS (
  SELECT MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
supplier_of AS (
  SELECT p.product_id, b.supplier_id
  FROM ${catalog}.${gold_schema}.dim_product AS p
  JOIN ${catalog}.${gold_schema}.dim_brand AS b ON b.brand_id = p.brand_id
  WHERE p.is_current
),
-- PROMO, stores: the existing promotion funding
promo_store AS (
  SELECT
    d.promo_id, d.month, s.supplier_id,
    SUM(d.promo_funding) AS entitlement_amount,
    CAST(0 AS DECIMAL(18, 2)) AS online_entitlement_amount,
    SUM(d.promo_discounts) AS adjustment_amount
  FROM ${catalog}.${gold_schema}.fct_merchandising_promo_product_day AS d
  JOIN supplier_of AS s ON s.product_id = d.product_id
  GROUP BY d.promo_id, d.month, s.supplier_id
),
-- PROMO, online: the same funding rule on the online promoted sales
online_calendar AS (
  SELECT store_id, product_id, business_date, promo_discounts, promo_id, funding_pct
  FROM (
    SELECT
      t.store_id, t.product_id, t.business_date, t.promo_discounts, p.promo_id, p.funding_pct,
      ROW_NUMBER() OVER (
        PARTITION BY t.store_id, t.product_id, t.business_date
        ORDER BY p.discount_pct DESC, p.promo_id
      ) AS rn
    FROM ${catalog}.${gold_schema}.fct_sales_product_day AS t
    JOIN ${catalog}.${silver_schema}.merchandising_promotion_items AS i
      ON i.product_id = t.product_id AND (i.store_id IS NULL OR i.store_id = t.store_id)
    JOIN ${catalog}.${silver_schema}.merchandising_promotions AS p
      ON p.promo_id = i.promo_id AND t.business_date BETWEEN p.start_date AND p.end_date
    WHERE t.channel = 'ONLINE' AND t.promo_units > 0
  ) AS ranked
  WHERE rn = 1
),
promo_online AS (
  SELECT
    c.promo_id,
    CAST(DATE_TRUNC('MONTH', c.business_date) AS DATE) AS month,
    s.supplier_id,
    CAST(SUM(c.promo_discounts * COALESCE(c.funding_pct, 0) / 100) AS DECIMAL(18, 2)) AS entitlement_amount,
    CAST(SUM(c.promo_discounts * COALESCE(c.funding_pct, 0) / 100) AS DECIMAL(18, 2)) AS online_entitlement_amount,
    CAST(SUM(c.promo_discounts) AS DECIMAL(18, 2)) AS adjustment_amount
  FROM online_calendar AS c
  JOIN supplier_of AS s ON s.product_id = c.product_id
  GROUP BY c.promo_id, CAST(DATE_TRUNC('MONTH', c.business_date) AS DATE), s.supplier_id
),
promo AS (
  SELECT
    promo_id, month, supplier_id,
    SUM(entitlement_amount) AS entitlement_amount,
    SUM(online_entitlement_amount) AS online_entitlement_amount,
    SUM(adjustment_amount) AS adjustment_amount
  FROM (SELECT * FROM promo_store UNION ALL SELECT * FROM promo_online) AS u
  GROUP BY promo_id, month, supplier_id
),
-- MARKDOWN: price drop x units sold on the days a markdown price is on the shelf
markdown_value AS (
  SELECT
    t.product_id,
    CAST(DATE_TRUNC('MONTH', t.business_date) AS DATE) AS month,
    t.business_date,
    SUM(t.units_sold - t.units_returned) * (pc.list_price - pc.new_price) AS value
  FROM ${catalog}.${gold_schema}.fct_sales_product_day AS t
  CROSS JOIN latest AS l
  JOIN ${catalog}.${gold_schema}.fct_merchandising_price_change AS pc
    ON pc.product_id = t.product_id AND pc.reason = 'MARKDOWN'
   AND t.business_date BETWEEN pc.valid_from AND COALESCE(pc.valid_to, l.latest_date)
  WHERE pc.list_price > pc.new_price
  GROUP BY t.product_id, t.business_date, pc.list_price, pc.new_price
),
markdown AS (
  SELECT
    v.product_id, v.month, s.supplier_id,
    CAST(SUM(CASE WHEN pt.product_id IS NULL THEN v.value * COALESCE(t.support_pct, 0) / 100 ELSE 0 END)
         AS DECIMAL(18, 2)) AS entitlement_amount,
    CAST(SUM(v.value) AS DECIMAL(18, 2)) AS adjustment_amount
  FROM markdown_value AS v
  JOIN supplier_of AS s ON s.product_id = v.product_id
  LEFT JOIN ${catalog}.${silver_schema}.merchandising_rafaksi_terms AS t
    ON t.supplier_id = s.supplier_id AND t.claim_type = 'MARKDOWN'
   AND v.business_date BETWEEN t.valid_from AND t.valid_to
  LEFT JOIN ${catalog}.${silver_schema}.merchandising_product_terms AS pt
    ON pt.product_id = v.product_id AND pt.purchase_type = 'CONSIGNMENT'
   AND v.business_date BETWEEN pt.valid_from AND COALESCE(pt.valid_to, DATE '9999-12-31')
  GROUP BY v.product_id, v.month, s.supplier_id
),
entitlement AS (
  SELECT
    'PROMO' AS claim_type, promo_id, CAST(NULL AS STRING) AS product_id, month, supplier_id,
    entitlement_amount, online_entitlement_amount, adjustment_amount
  FROM promo
  UNION ALL
  SELECT
    'MARKDOWN', CAST(NULL AS STRING), product_id, month, supplier_id,
    entitlement_amount, CAST(0 AS DECIMAL(18, 2)), adjustment_amount
  FROM markdown
),
claims AS (
  SELECT
    claim_type, promo_id, product_id, supplier_id,
    CAST(DATE_TRUNC('MONTH', period_start) AS DATE) AS month,
    COUNT(1) AS claims,
    COUNT_IF(status <> 'SUBMITTED') AS claims_decided,
    COUNT_IF(status = 'REJECTED') AS claims_rejected,
    COUNT_IF(status = 'SETTLED') AS claims_settled,
    SUM(claimed_amount) AS claimed_amount,
    SUM(COALESCE(approved_amount, 0)) AS approved_amount,
    SUM(CASE WHEN status = 'REJECTED' THEN claimed_amount ELSE 0 END) AS rejected_amount,
    SUM(COALESCE(settled_amount, 0)) AS settled_amount,
    SUM(CASE WHEN status = 'SUBMITTED' THEN claimed_amount
             WHEN status = 'APPROVED' THEN approved_amount ELSE 0 END) AS outstanding_amount,
    SUM(CASE WHEN status = 'SETTLED' THEN approved_amount - COALESCE(settled_amount, 0) ELSE 0 END)
      AS short_paid_amount,
    SUM(CASE WHEN status = 'SETTLED' THEN datediff(settled_date, submitted_date) ELSE 0 END)
      AS days_to_settle_total
  FROM ${catalog}.${silver_schema}.merchandising_supplier_claims
  GROUP BY claim_type, promo_id, product_id, supplier_id, CAST(DATE_TRUNC('MONTH', period_start) AS DATE)
),
joined AS (
  SELECT
    COALESCE(e.month, c.month) AS month,
    COALESCE(e.supplier_id, c.supplier_id) AS supplier_id,
    COALESCE(e.claim_type, c.claim_type) AS claim_type,
    COALESCE(e.promo_id, c.promo_id) AS promo_id,
    COALESCE(e.product_id, c.product_id) AS product_id,
    COALESCE(e.entitlement_amount, 0) AS entitlement_amount,
    COALESCE(e.online_entitlement_amount, 0) AS online_entitlement_amount,
    COALESCE(e.adjustment_amount, 0) AS adjustment_amount,
    c.claims, c.claims_decided, c.claims_rejected, c.claims_settled,
    c.claimed_amount, c.approved_amount, c.rejected_amount, c.settled_amount,
    c.outstanding_amount, c.short_paid_amount, c.days_to_settle_total
  FROM entitlement AS e
  FULL OUTER JOIN claims AS c
    ON e.month = c.month AND e.supplier_id = c.supplier_id AND e.claim_type = c.claim_type
   AND e.promo_id <=> c.promo_id AND e.product_id <=> c.product_id
)
SELECT
  j.month,
  j.supplier_id,
  j.claim_type,
  j.promo_id,
  pr.promo_name,
  j.product_id,
  COALESCE(j.promo_id, j.product_id) AS item_key,
  CAST(j.entitlement_amount AS DECIMAL(18, 2)) AS entitlement_amount,
  CAST(j.online_entitlement_amount AS DECIMAL(18, 2)) AS online_entitlement_amount,
  CAST(j.adjustment_amount AS DECIMAL(18, 2)) AS adjustment_amount,
  l.latest_date >= date_add(last_day(j.month), 10) AS claim_window_closed,
  CAST(CASE WHEN l.latest_date >= date_add(last_day(j.month), 10) THEN j.entitlement_amount ELSE 0 END
       AS DECIMAL(18, 2)) AS due_entitlement_amount,
  CAST(COALESCE(j.claims, 0) AS BIGINT) AS claims,
  CAST(COALESCE(j.claims_decided, 0) AS BIGINT) AS claims_decided,
  CAST(COALESCE(j.claims_rejected, 0) AS BIGINT) AS claims_rejected,
  CAST(COALESCE(j.claims_settled, 0) AS BIGINT) AS claims_settled,
  CAST(COALESCE(j.claimed_amount, 0) AS DECIMAL(18, 2)) AS claimed_amount,
  CAST(COALESCE(j.approved_amount, 0) AS DECIMAL(18, 2)) AS approved_amount,
  CAST(COALESCE(j.rejected_amount, 0) AS DECIMAL(18, 2)) AS rejected_amount,
  CAST(COALESCE(j.settled_amount, 0) AS DECIMAL(18, 2)) AS settled_amount,
  CAST(CASE WHEN l.latest_date >= date_add(last_day(j.month), 10)
            THEN j.entitlement_amount - COALESCE(j.claimed_amount, 0) ELSE 0 END
       AS DECIMAL(18, 2)) AS unclaimed_amount,
  CAST(COALESCE(j.outstanding_amount, 0) AS DECIMAL(18, 2)) AS outstanding_amount,
  CAST(COALESCE(j.short_paid_amount, 0) AS DECIMAL(18, 2)) AS short_paid_amount,
  CAST(COALESCE(j.days_to_settle_total, 0) AS BIGINT) AS days_to_settle_total,
  j.month = CAST(DATE_TRUNC('MONTH', l.latest_date) AS DATE) AS is_current_month
FROM joined AS j
CROSS JOIN latest AS l
LEFT JOIN ${catalog}.${silver_schema}.merchandising_promotions AS pr ON pr.promo_id = j.promo_id
