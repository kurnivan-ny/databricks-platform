-- Merchandising view of the day per physical store and product: the sales measures of
-- gold.fct_sales_product_day (STORE channel) next to what only merchandising knows: sales at
-- list price and markdown, supplier funding of the promotion, and the day's closing stock.
-- Keys, measures and region only; store and product attributes come from core's gold.dim_store /
-- gold.dim_product (metric-view joins).
--   * Sales: units_sold, gross_sales, discounts, returns, net_sales, cogs and the promo_* columns
--     are read as they are from gold.fct_sales_product_day, so net sales (gross - discounts -
--     returns) and cogs (net of returns) are the sales project's definitions; gross margin in the
--     metric view = net_sales - cogs. No receipt lines (silver) are read here.
--   * promo_id: the promotion of the calendar that covers the store, product and day; with
--     overlapping promotions the deepest discount (then the lowest id). Set only on days with
--     promoted units (promo_units > 0), NULL otherwise. promo_funding = promo_discounts x the
--     promotion's supplier funding share.
--   * List price (approximation): sales gold has no line prices, so list_gross_sales =
--     units_sold x the LIST price of silver.merchandising_price_history in force on the day, never
--     below the average price actually charged (gross_sales / units_sold). markdown_amount =
--     list_gross_sales - gross_sales, the value a seasonal markdown took off the list price.
--     Prices change at midnight, so a day carries one shelf price; an off-list price in the
--     till on a non-markdown day (price override) is counted as no markdown, never negative.
--   * closing_stock / stock_value come from gold.fct_inventory_stock_day (stores only;
--     stock_value is at current unit cost). One row per store, product and day of the stock
--     fact, plus days with sales but no stock row.
-- *_py (last year, same store, product and calendar day) are added by the table builder.
WITH sales AS (
  SELECT
    store_id, product_id, business_date, units_sold, gross_sales, discounts, returns,
    net_sales, cogs, promo_units, promo_gross_sales, promo_discounts
  FROM ${catalog}.${gold_schema}.fct_sales_product_day
  WHERE channel = 'STORE'
),
list_prices AS (
  SELECT
    product_id,
    valid_from,
    unit_price AS list_price,
    LEAD(valid_from) OVER (PARTITION BY product_id ORDER BY valid_from) AS valid_to
  FROM ${catalog}.${silver_schema}.merchandising_price_history
  WHERE reason = 'LIST'
),
promo_calendar AS (
  SELECT store_id, product_id, business_date, promo_id, funding_pct
  FROM (
    SELECT
      t.store_id, t.product_id, t.business_date, p.promo_id, p.funding_pct,
      ROW_NUMBER() OVER (
        PARTITION BY t.store_id, t.product_id, t.business_date
        ORDER BY p.discount_pct DESC, p.promo_id
      ) AS rn
    FROM sales AS t
    JOIN ${catalog}.${silver_schema}.merchandising_promotion_items AS i
      ON i.product_id = t.product_id AND (i.store_id IS NULL OR i.store_id = t.store_id)
    JOIN ${catalog}.${silver_schema}.merchandising_promotions AS p
      ON p.promo_id = i.promo_id AND t.business_date BETWEEN p.start_date AND p.end_date
    WHERE t.promo_units > 0
  ) AS ranked
  WHERE rn = 1
),
stock AS (
  SELECT store_id, product_id, business_date, closing_stock, stock_value
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
),
spine AS (
  SELECT store_id, product_id, business_date FROM stock
  UNION
  SELECT store_id, product_id, business_date FROM sales
),
latest AS (
  SELECT MAX(business_date) AS latest_date FROM spine
)
SELECT
  k.business_date,
  CAST(DATE_TRUNC('MONTH', k.business_date) AS DATE) AS month,
  k.store_id,
  s.region,
  k.product_id,
  c.promo_id,
  CAST(COALESCE(t.units_sold, 0) AS BIGINT) AS units_sold,
  CAST(COALESCE(t.gross_sales, 0) AS DECIMAL(18, 2)) AS gross_sales,
  CAST(COALESCE(t.discounts, 0) AS DECIMAL(18, 2)) AS discounts,
  CAST(COALESCE(t.returns, 0) AS DECIMAL(18, 2)) AS returns,
  CAST(COALESCE(t.net_sales, 0) AS DECIMAL(18, 2)) AS net_sales,
  CAST(COALESCE(t.cogs, 0) AS DECIMAL(18, 2)) AS cogs,
  CAST(COALESCE(t.units_sold, 0)
       * GREATEST(COALESCE(lp.list_price, 0), COALESCE(t.gross_sales / NULLIF(t.units_sold, 0), 0))
       AS DECIMAL(18, 2)) AS list_gross_sales,
  CAST(COALESCE(t.units_sold, 0)
       * GREATEST(COALESCE(lp.list_price, 0), COALESCE(t.gross_sales / NULLIF(t.units_sold, 0), 0))
       - COALESCE(t.gross_sales, 0) AS DECIMAL(18, 2)) AS markdown_amount,
  CAST(COALESCE(t.promo_units, 0) AS BIGINT) AS promo_units,
  CAST(COALESCE(t.promo_gross_sales, 0) AS DECIMAL(18, 2)) AS promo_gross_sales,
  CAST(COALESCE(t.promo_discounts, 0) AS DECIMAL(18, 2)) AS promo_discounts,
  CAST(COALESCE(t.promo_gross_sales, 0) - COALESCE(t.promo_discounts, 0) AS DECIMAL(18, 2)) AS promo_net_sales,
  CAST(COALESCE(t.promo_discounts, 0) * COALESCE(c.funding_pct, 0) / 100 AS DECIMAL(18, 2)) AS promo_funding,
  CAST(st.closing_stock AS BIGINT) AS closing_stock,
  CAST(st.stock_value AS DECIMAL(32, 2)) AS stock_value,
  k.business_date = l.latest_date AS is_latest,
  DATE_TRUNC('MONTH', k.business_date) = DATE_TRUNC('MONTH', l.latest_date) AS is_current_month
FROM spine AS k
CROSS JOIN latest AS l
JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = k.store_id AND s.is_current AND NOT s.is_virtual
LEFT JOIN sales AS t
  ON t.store_id = k.store_id AND t.product_id = k.product_id AND t.business_date = k.business_date
LEFT JOIN list_prices AS lp
  ON lp.product_id = k.product_id
 AND k.business_date >= lp.valid_from
 AND (lp.valid_to IS NULL OR k.business_date < lp.valid_to)
LEFT JOIN promo_calendar AS c
  ON c.store_id = k.store_id AND c.product_id = k.product_id AND c.business_date = k.business_date
LEFT JOIN stock AS st
  ON st.store_id = k.store_id AND st.product_id = k.product_id AND st.business_date = k.business_date
