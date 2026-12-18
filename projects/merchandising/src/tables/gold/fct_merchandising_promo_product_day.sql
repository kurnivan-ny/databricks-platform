-- Promotion performance per store, product and promotion day: units sold against what the
-- store normally sells of the product (the baseline).
--   * One row per store, product and day of a promotion (promotions start Mondays and may
--     overlap): when promotions overlap, the row belongs to the one with the deepest discount
--     (the same rule as promo_id in fct_merchandising_sales_day). The promotion calendar is
--     silver.merchandising_promotions x merchandising_promotion_items (an empty store = every
--     store). Rows exist only for days the store stocked or sold the product (a row in
--     fct_merchandising_sales_day), up to the latest sales day.
--   * Units and sales come from gold.fct_sales_product_day (STORE channel): units_sold and
--     net_sales are the whole product that day, promo_* the part sold on promotion (promo_id
--     set on the till). promo_funding = promo_discounts x the promotion's supplier funding share.
--   * baseline_units = the product's average units per day in that store over the 28 days
--     before the promotion started, leaving out days with promotion sales; NULL when fewer
--     than 14 such days exist (new store or product). It is a plain average: it knows
--     nothing about season, weekday or stockouts.
--   * Promo ROI (phase 13.4), for rows with a baseline and sales: incremental_margin = (units_sold -
--     baseline) x the day's average margin per unit ((net sales - cogs) / units sold, sales gold,
--     after returns); baselined_promo_cost = promo discounts - supplier funding, the retailer's net
--     cost of the promotion on those rows. ROI = SUM(incremental_margin) / SUM(baselined_promo_cost).
--     A day below its baseline counts as negative incremental margin. cogs is the day's cogs of the
--     product (sales gold). The ROI uses COALESCE(forecast_baseline_units, baseline_units).
--   * forecast_baseline_units is reserved for the weekly forecast of phase 9 (NULL until
--     then). When it is filled, the metric view switches its baseline to
--     COALESCE(forecast_baseline_units, baseline_units); nothing else changes.
WITH latest AS (
  SELECT MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
started AS (
  SELECT p.promo_id, p.promo_name, p.mechanism, p.discount_pct, p.funding_pct,
         p.start_date, p.end_date, LEAST(p.end_date, l.latest_date) AS last_day
  FROM ${catalog}.${silver_schema}.merchandising_promotions AS p
  CROSS JOIN latest AS l
  WHERE p.start_date <= l.latest_date AND p.end_date >= p.start_date
),
promo_days AS (
  SELECT
    p.promo_id, p.promo_name, p.mechanism, p.discount_pct, p.funding_pct,
    p.start_date, p.end_date, i.product_id, s.store_id, d.business_date
  FROM started AS p
  JOIN ${catalog}.${silver_schema}.merchandising_promotion_items AS i
    ON i.promo_id = p.promo_id
  JOIN ${catalog}.${gold_schema}.dim_store AS s
    ON s.is_current AND NOT s.is_virtual AND (i.store_id IS NULL OR i.store_id = s.store_id)
  LATERAL VIEW explode(sequence(p.start_date, p.last_day, INTERVAL 1 DAY)) d AS business_date
),
picked AS (
  SELECT *
  FROM (
    SELECT
      pd.*,
      ROW_NUMBER() OVER (
        PARTITION BY pd.store_id, pd.product_id, pd.business_date
        ORDER BY pd.discount_pct DESC, pd.promo_id
      ) AS rn
    FROM promo_days AS pd
    JOIN ${catalog}.${gold_schema}.fct_merchandising_sales_day AS sd
      ON sd.store_id = pd.store_id AND sd.product_id = pd.product_id
     AND sd.business_date = pd.business_date
  ) AS ranked
  WHERE rn = 1
),
baseline AS (
  SELECT
    k.promo_id, k.store_id, k.product_id,
    AVG(h.units_sold) AS avg_units,
    COUNT(h.business_date) AS baseline_days
  FROM (SELECT DISTINCT promo_id, store_id, product_id, start_date FROM picked) AS k
  JOIN ${catalog}.${gold_schema}.fct_merchandising_sales_day AS h
    ON h.store_id = k.store_id AND h.product_id = k.product_id
   AND h.business_date >= date_sub(k.start_date, 28) AND h.business_date < k.start_date
   AND h.promo_id IS NULL
  GROUP BY k.promo_id, k.store_id, k.product_id
),
promo_rows AS (
SELECT
  p.business_date,
  CAST(DATE_TRUNC('MONTH', p.business_date) AS DATE) AS month,
  p.promo_id,
  p.store_id,
  sd.region,
  p.product_id,
  p.promo_name,
  p.mechanism,
  p.discount_pct,
  p.funding_pct,
  p.start_date,
  p.end_date,
  datediff(p.business_date, p.start_date) + 1 AS day_of_promo,
  CAST(COALESCE(g.units_sold, 0) AS BIGINT) AS units_sold,
  CAST(COALESCE(g.net_sales, 0) AS DECIMAL(18, 2)) AS net_sales,
  CAST(COALESCE(g.cogs, 0) AS DECIMAL(18, 2)) AS cogs,
  CAST(COALESCE(g.promo_units, 0) AS BIGINT) AS promo_units,
  CAST(COALESCE(g.promo_gross_sales, 0) AS DECIMAL(18, 2)) AS promo_gross_sales,
  CAST(COALESCE(g.promo_discounts, 0) AS DECIMAL(18, 2)) AS promo_discounts,
  CAST(COALESCE(g.promo_gross_sales, 0) - COALESCE(g.promo_discounts, 0) AS DECIMAL(18, 2)) AS promo_net_sales,
  CAST(COALESCE(g.promo_discounts, 0) * COALESCE(p.funding_pct, 0) / 100 AS DECIMAL(18, 2)) AS promo_funding,
  CAST(CASE WHEN b.baseline_days >= 14 THEN b.avg_units END AS DECIMAL(12, 4)) AS baseline_units,
  COALESCE(b.baseline_days, 0) AS baseline_days,
  CAST(NULL AS DECIMAL(12, 4)) AS forecast_baseline_units,
  sd.is_current_month
FROM picked AS p
JOIN ${catalog}.${gold_schema}.fct_merchandising_sales_day AS sd
  ON sd.store_id = p.store_id AND sd.product_id = p.product_id
 AND sd.business_date = p.business_date
LEFT JOIN ${catalog}.${gold_schema}.fct_sales_product_day AS g
  ON g.store_id = p.store_id AND g.product_id = p.product_id
 AND g.business_date = p.business_date AND g.channel = 'STORE'
LEFT JOIN baseline AS b
  ON b.promo_id = p.promo_id AND b.store_id = p.store_id AND b.product_id = p.product_id
)
SELECT
  r.*,
  CAST(CASE
    WHEN COALESCE(r.forecast_baseline_units, r.baseline_units) IS NOT NULL AND r.units_sold > 0
    THEN (r.units_sold - COALESCE(r.forecast_baseline_units, r.baseline_units))
         * (r.net_sales - r.cogs) / r.units_sold
  END AS DECIMAL(18, 2)) AS incremental_margin,
  CAST(CASE
    WHEN COALESCE(r.forecast_baseline_units, r.baseline_units) IS NOT NULL AND r.units_sold > 0
    THEN r.promo_discounts - r.promo_funding
    ELSE 0
  END AS DECIMAL(18, 2)) AS baselined_promo_cost
FROM promo_rows AS r
