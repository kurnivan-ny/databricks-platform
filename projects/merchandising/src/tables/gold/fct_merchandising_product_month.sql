-- Merchandising view per product and month (chain-wide, store channel): sales and margin, the
-- stock ledger for sell-through, the ABC class, own brand, purchase type and new products.
-- Chain level: no store and no region. Keys, measures and flags only; attributes in gold.dim_product.
--   * Sales: summed from fct_merchandising_sales_day (units, gross, discounts, returns, net sales,
--     cogs, list-price sales, markdown, promotion) so net sales and margin are the sales project's
--     definitions. stock_value_avg = the product's stock value at cost summed over the store-days
--     of the month / the days of the month with data = its average stock value at cost.
--   * Sell-through = ledger_units_sold / (opening_units + received_units): the stock ledger of
--     gold.fct_inventory_stock_day (units sold = SALE movements, received = OPENING and RECEIPT
--     movements, so a store's opening stock counts as received on its first day). opening_units =
--     the closing stock of the previous month's last day (chain total, never below 0);
--     closing_units = the closing stock of the month's last day with data.
--   * ABC class: products ranked by net sales over the month and the two before (net_sales_3m);
--     A = the products that together make the first 80 % of the chain's net sales (the product
--     crossing 80 % included), B = up to 95 %, C = the rest and products without sales. The
--     80 / 15 / 5 cut-offs are the usual Pareto convention.
--   * New product: first_sale_date = the first day with units sold; is_new_product = the first sale
--     lies after the first sales day of the data (the original range is not new) and at most
--     89 days before the month's last day with data (90 days).
--   * is_own_brand and supplier_id are the current brand's (gold.dim_product / dim_brand);
--     purchase_type = the product terms in force at the month's end (OUTRIGHT when unknown).
-- *_py (last year, same product, same month) are added by the table builder.
WITH latest AS (
  SELECT MAX(business_date) AS latest_date, MIN(business_date) AS first_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
days AS (
  SELECT month, COUNT(DISTINCT business_date) AS days_with_data, MAX(business_date) AS last_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
  GROUP BY month
),
sales AS (
  SELECT
    month,
    product_id,
    SUM(units_sold) AS units_sold,
    SUM(gross_sales) AS gross_sales,
    SUM(discounts) AS discounts,
    SUM(returns) AS returns,
    SUM(net_sales) AS net_sales,
    SUM(cogs) AS cogs,
    SUM(list_gross_sales) AS list_gross_sales,
    SUM(markdown_amount) AS markdown_amount,
    SUM(promo_units) AS promo_units,
    SUM(promo_net_sales) AS promo_net_sales,
    SUM(stock_value) AS stock_days_sum
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
  GROUP BY month, product_id
),
ledger AS (
  SELECT
    month,
    product_id,
    SUM(units_received) AS received_units,
    SUM(units_sold) AS ledger_units_sold
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
  GROUP BY month, product_id
),
closing AS (
  SELECT s.month, s.product_id, SUM(s.closing_stock) AS closing_units
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day AS s
  JOIN days AS d ON d.month = s.month AND d.last_date = s.business_date
  GROUP BY s.month, s.product_id
),
first_sale AS (
  SELECT product_id, MIN(business_date) AS first_sale_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
  WHERE units_sold > 0
  GROUP BY product_id
),
net3 AS (
  SELECT a.month, a.product_id, SUM(b.net_sales) AS net_sales_3m
  FROM sales AS a
  JOIN sales AS b
    ON b.product_id = a.product_id AND b.month BETWEEN add_months(a.month, -2) AND a.month
  GROUP BY a.month, a.product_id
),
ranked AS (
  SELECT
    month,
    product_id,
    net_sales_3m,
    SUM(net_sales_3m) OVER (
      PARTITION BY month ORDER BY net_sales_3m DESC, product_id
      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
    ) AS sales_before,
    SUM(net_sales_3m) OVER (PARTITION BY month) AS sales_total
  FROM net3
  WHERE net_sales_3m > 0
),
terms AS (
  SELECT month, product_id, purchase_type
  FROM (
    SELECT
      m.month,
      m.product_id,
      t.purchase_type,
      ROW_NUMBER() OVER (PARTITION BY m.month, m.product_id ORDER BY t.valid_from DESC) AS rn
    FROM sales AS m
    JOIN ${catalog}.${silver_schema}.merchandising_product_terms AS t
      ON t.product_id = m.product_id
     AND t.valid_from <= last_day(m.month)
     AND (t.valid_to IS NULL OR t.valid_to >= m.month)
  ) AS ranked_terms
  WHERE rn = 1
)
SELECT
  s.month,
  s.product_id,
  b.supplier_id,
  COALESCE(p.is_own_brand, FALSE) AS is_own_brand,
  COALESCE(t.purchase_type, 'OUTRIGHT') AS purchase_type,
  CASE
    WHEN r.product_id IS NULL THEN 'C'
    WHEN COALESCE(r.sales_before, 0) * 100 < 80 * r.sales_total THEN 'A'
    WHEN COALESCE(r.sales_before, 0) * 100 < 95 * r.sales_total THEN 'B'
    ELSE 'C'
  END AS abc_class,
  f.first_sale_date,
  COALESCE(f.first_sale_date > l.first_date AND datediff(d.last_date, f.first_sale_date) BETWEEN 0 AND 89, FALSE) AS is_new_product,
  CAST(s.units_sold AS BIGINT) AS units_sold,
  CAST(s.gross_sales AS DECIMAL(18, 2)) AS gross_sales,
  CAST(s.discounts AS DECIMAL(18, 2)) AS discounts,
  CAST(s.returns AS DECIMAL(18, 2)) AS returns,
  CAST(s.net_sales AS DECIMAL(18, 2)) AS net_sales,
  CAST(s.cogs AS DECIMAL(18, 2)) AS cogs,
  CAST(s.list_gross_sales AS DECIMAL(18, 2)) AS list_gross_sales,
  CAST(s.markdown_amount AS DECIMAL(18, 2)) AS markdown_amount,
  CAST(s.promo_units AS BIGINT) AS promo_units,
  CAST(s.promo_net_sales AS DECIMAL(18, 2)) AS promo_net_sales,
  CAST(COALESCE(s.stock_days_sum, 0) / d.days_with_data AS DECIMAL(18, 2)) AS stock_value_avg,
  CAST(COALESCE(g.ledger_units_sold, 0) AS BIGINT) AS ledger_units_sold,
  CAST(COALESCE(g.received_units, 0) AS BIGINT) AS received_units,
  CAST(GREATEST(COALESCE(pc.closing_units, 0), 0) AS BIGINT) AS opening_units,
  CAST(GREATEST(COALESCE(c.closing_units, 0), 0) AS BIGINT) AS closing_units,
  CAST(COALESCE(n.net_sales_3m, 0) AS DECIMAL(18, 2)) AS net_sales_3m,
  s.month = DATE_TRUNC('MONTH', l.latest_date) AS is_current_month
FROM sales AS s
CROSS JOIN latest AS l
JOIN days AS d ON d.month = s.month
LEFT JOIN ledger AS g ON g.month = s.month AND g.product_id = s.product_id
LEFT JOIN closing AS c ON c.month = s.month AND c.product_id = s.product_id
LEFT JOIN closing AS pc ON pc.month = add_months(s.month, -1) AND pc.product_id = s.product_id
LEFT JOIN first_sale AS f ON f.product_id = s.product_id
LEFT JOIN net3 AS n ON n.month = s.month AND n.product_id = s.product_id
LEFT JOIN ranked AS r ON r.month = s.month AND r.product_id = s.product_id
LEFT JOIN terms AS t ON t.month = s.month AND t.product_id = s.product_id
LEFT JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = s.product_id AND p.is_current
LEFT JOIN ${catalog}.${gold_schema}.dim_brand AS b ON b.brand_id = p.brand_id
