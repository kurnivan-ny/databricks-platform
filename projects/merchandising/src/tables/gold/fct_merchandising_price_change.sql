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
  DATE_TRUNC('MONTH', o.valid_from) = DATE_TRUNC('MONTH', l.latest_date) AS is_current_month
FROM ordered AS o
CROSS JOIN latest AS l
