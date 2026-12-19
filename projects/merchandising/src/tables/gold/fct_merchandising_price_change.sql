-- One row per shelf price change of a product (price list level: no store, so no region).
--   * is_list_change: a LIST price that differs from the previous LIST price (the first row
--     of a product is its opening price, not a change; the return to list after a markdown
--     is a markdown end, not a list change unless the list price moved meanwhile).
--   * is_markdown_start / is_markdown_end: a seasonal clearance price begins / ends.
--   * list_price is the list price in force; for a MARKDOWN row, markdown_depth_pct is how far
--     the clearance price sits below it. valid_to is the day before the next change (NULL =
--     still in force).
--   * The list price inside a markdown is the list price before it: a list change during a
--     markdown shows up when the markdown ends.
--   * Price elasticity (phase 13.4, simple and indicative): units sold per day over the 28 days
--     after the change (up to the next price change) against the 28 days before it, chain-wide
--     (all stores, store channel, days the product has a stock or sales row), needing at least
--     14 days on each side. elasticity = (units per day after / units per day before - 1) /
--     change_pct, for changes of at least 2 % either way; NULL otherwise, so a product without
--     such a change has no elasticity. Seasonality, promotions and range changes are not removed.
--   * Markdown effectiveness: for a markdown start, the markdown window runs from the start to the
--     day before the next price change (to the latest sales day while it runs). md_units, md_net_sales
--     and markdown_cogs are the chain sales in that window; md_stock_units_at_start = the chain's
--     closing stock the day before the markdown starts, so sell-through = md_units / stock at start
--     (receipts during the window can lift it above 1) and margin after markdown =
--     (md_net_sales - markdown_cogs) / md_net_sales. NULL / 0 on other rows.
WITH ordered AS (
  SELECT
    product_id,
    valid_from,
    unit_price,
    reason,
    LAG(unit_price) OVER w AS prev_price,
    LAG(reason) OVER w AS prev_reason,
    date_sub(LEAD(valid_from) OVER w, 1) AS valid_to,
    last(CASE WHEN reason = 'LIST' THEN unit_price END, TRUE) OVER (
      PARTITION BY product_id ORDER BY valid_from
      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
    ) AS prev_list_price,
    last(CASE WHEN reason = 'LIST' THEN unit_price END, TRUE) OVER (
      PARTITION BY product_id ORDER BY valid_from
      ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS list_price
  FROM ${catalog}.${silver_schema}.merchandising_price_history
  WINDOW w AS (PARTITION BY product_id ORDER BY valid_from)
),
latest AS (
  SELECT MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
product_day AS (
  SELECT
    product_id,
    business_date,
    SUM(units_sold) AS units_sold,
    SUM(net_sales) AS net_sales,
    SUM(cogs) AS goods_value
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
  GROUP BY product_id, business_date
),
events AS (
  SELECT
    o.product_id,
    o.valid_from,
    o.is_markdown_start,
    date_sub(o.valid_from, 28) AS before_from,
    LEAST(COALESCE(o.valid_to, l.latest_date), date_add(o.valid_from, 27)) AS after_to,
    COALESCE(o.valid_to, l.latest_date) AS window_to,
    CASE WHEN o.is_markdown_start THEN COALESCE(o.valid_to, l.latest_date)
         ELSE LEAST(COALESCE(o.valid_to, l.latest_date), date_add(o.valid_from, 27)) END AS scan_to
  FROM (
    SELECT
      product_id, valid_from, valid_to,
      reason = 'MARKDOWN' AND (prev_reason IS NULL OR prev_reason = 'LIST') AS is_markdown_start
    FROM ordered
  ) AS o
  CROSS JOIN latest AS l
),
windows AS (
  SELECT
    e.product_id,
    e.valid_from,
    SUM(CASE WHEN d.business_date < e.valid_from THEN d.units_sold ELSE 0 END) AS units_before,
    COUNT(CASE WHEN d.business_date < e.valid_from THEN 1 END) AS days_before,
    SUM(CASE WHEN d.business_date >= e.valid_from AND d.business_date <= e.after_to
             THEN d.units_sold ELSE 0 END) AS units_after,
    COUNT(CASE WHEN d.business_date >= e.valid_from AND d.business_date <= e.after_to THEN 1 END) AS days_after,
    SUM(CASE WHEN e.is_markdown_start AND d.business_date >= e.valid_from AND d.business_date <= e.window_to
             THEN d.units_sold ELSE 0 END) AS md_units,
    SUM(CASE WHEN e.is_markdown_start AND d.business_date >= e.valid_from AND d.business_date <= e.window_to
             THEN d.net_sales ELSE 0 END) AS md_net_sales,
    SUM(CASE WHEN e.is_markdown_start AND d.business_date >= e.valid_from AND d.business_date <= e.window_to
             THEN d.goods_value ELSE 0 END) AS md_goods_value,
    COUNT(CASE WHEN e.is_markdown_start AND d.business_date >= e.valid_from AND d.business_date <= e.window_to
               THEN 1 END) AS md_days
  FROM events AS e
  JOIN product_day AS d
    ON d.product_id = e.product_id
   AND d.business_date >= e.before_from
   AND d.business_date <= e.scan_to
  GROUP BY e.product_id, e.valid_from
),
stock_at_start AS (
  SELECT e.product_id, e.valid_from, SUM(s.closing_stock) AS stock_units
  FROM events AS e
  JOIN ${catalog}.${gold_schema}.fct_inventory_stock_day AS s
    ON s.product_id = e.product_id AND s.business_date = date_sub(e.valid_from, 1)
  WHERE e.is_markdown_start
  GROUP BY e.product_id, e.valid_from
)
SELECT
  o.product_id,
  o.valid_from,
  CAST(DATE_TRUNC('MONTH', o.valid_from) AS DATE) AS month,
  o.valid_to,
  o.reason,
  o.unit_price AS new_price,
  o.prev_price,
  o.list_price,
  CAST((o.unit_price - o.prev_price) / NULLIF(o.prev_price, 0) AS DECIMAL(9, 4)) AS change_pct,
  o.reason = 'LIST' AND o.prev_list_price IS NOT NULL AND o.unit_price <> o.prev_list_price AS is_list_change,
  o.reason = 'MARKDOWN' AND (o.prev_reason IS NULL OR o.prev_reason = 'LIST') AS is_markdown_start,
  o.reason = 'LIST' AND o.prev_reason = 'MARKDOWN' AS is_markdown_end,
  CAST(CASE WHEN o.reason = 'MARKDOWN' THEN (o.list_price - o.unit_price) / NULLIF(o.list_price, 0) END
       AS DECIMAL(9, 4)) AS markdown_depth_pct,
  CAST(CASE
    WHEN o.prev_price IS NOT NULL AND ABS(o.unit_price - o.prev_price) >= 0.02 * o.prev_price
      AND w.days_before >= 14 AND w.days_after >= 14 AND w.units_before > 0
    THEN ((w.units_after / w.days_after) / (w.units_before / w.days_before) - 1)
         / ((o.unit_price - o.prev_price) / o.prev_price)
  END AS DECIMAL(12, 4)) AS elasticity,
  CAST(CASE WHEN w.days_before >= 14 THEN w.units_before / w.days_before END AS DECIMAL(14, 4)) AS units_per_day_before,
  CAST(CASE WHEN w.days_after >= 14 THEN w.units_after / w.days_after END AS DECIMAL(14, 4)) AS units_per_day_after,
  CAST(CASE WHEN o.reason = 'MARKDOWN' AND (o.prev_reason IS NULL OR o.prev_reason = 'LIST')
            THEN COALESCE(w.md_units, 0) ELSE 0 END AS BIGINT) AS md_units,
  CAST(CASE WHEN o.reason = 'MARKDOWN' AND (o.prev_reason IS NULL OR o.prev_reason = 'LIST')
            THEN COALESCE(w.md_net_sales, 0) ELSE 0 END AS DECIMAL(18, 2)) AS md_net_sales,
  CAST(CASE WHEN o.reason = 'MARKDOWN' AND (o.prev_reason IS NULL OR o.prev_reason = 'LIST')
            THEN COALESCE(w.md_goods_value, 0) ELSE 0 END AS DECIMAL(18, 2)) AS markdown_cogs,
  CAST(CASE WHEN o.reason = 'MARKDOWN' AND (o.prev_reason IS NULL OR o.prev_reason = 'LIST')
            THEN COALESCE(w.md_days, 0) ELSE 0 END AS INT) AS md_days,
  CAST(CASE WHEN o.reason = 'MARKDOWN' AND (o.prev_reason IS NULL OR o.prev_reason = 'LIST')
            THEN GREATEST(COALESCE(st.stock_units, 0), 0) ELSE 0 END AS BIGINT) AS md_stock_units_at_start,
  o.valid_to IS NULL AS is_ongoing,
  DATE_TRUNC('MONTH', o.valid_from) = DATE_TRUNC('MONTH', l.latest_date) AS is_current_month
FROM ordered AS o
CROSS JOIN latest AS l
LEFT JOIN windows AS w ON w.product_id = o.product_id AND w.valid_from = o.valid_from
LEFT JOIN stock_at_start AS st ON st.product_id = o.product_id AND st.valid_from = o.valid_from
