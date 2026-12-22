-- Working capital per month, company level (phase 13.8). Every money value is confidential.
-- Month-end snapshots (the running month: the latest data day), never summed over days:
--   stock_value_outright / _consignment   store stock at current unit cost by purchase type
--                                         (inventory gold fct_inventory_health_day; consignment stock is
--                                         owned by the supplier until sold)
--   stock_value_dc                        DC stock at current unit cost (fct_inventory_dc_stock_day)
--   gift_card_liability                   outstanding gift card and store credit balance, all issuing
--                                         stores (sales gold fct_sales_giftcard_day closing_balance, at the
--                                         last gift card day of the month up to the period end)
-- Flows of the month:
--   cogs                                  COGS of the company P&L (fct_finance_company_month)
--   sales_cost_outright / _consignment    units sold at unit cost by purchase type (same basis as the stock)
--   days_in_period                        calendar days of the month, or the days elapsed in the running month
-- *_py: last year, like for like (the snapshots at the same calendar day one year earlier, from the
-- sources' own *_py columns; cogs_py of the company P&L; the same number of days). NULL without last year.
-- payable_days_placeholder = 30: there is no supplier payable, invoice or payment-term data in any gold
-- table, so days payable outstanding (DPO) cannot be measured. The constant is a PLACEHOLDER so that the
-- cash conversion cycle can be shown; replace it when supplier invoices exist. Checked 2026-12-22: the
-- Neon sources have no payment terms either (merch.supplier_terms holds back-margin rates only), so a
-- purchase-weighted DPO cannot be derived and the 30 days stay a placeholder.
-- Stock columns are NULL for months before the stock history starts (no DIO then).
WITH latest AS (
  SELECT MAX(business_date) AS latest_date FROM ${catalog}.${gold_schema}.fct_inventory_dc_stock_day
),
period AS (
  SELECT
    c.month,
    c.cogs,
    c.cogs_py,
    c.is_current_month,
    LEAST(last_day(c.month), l.latest_date) AS period_end,
    datediff(LEAST(last_day(c.month), l.latest_date), c.month) + 1 AS days_in_period
  FROM ${catalog}.${gold_schema}.fct_finance_company_month AS c
  CROSS JOIN latest AS l
),
store_stock AS (
  SELECT
    p.month,
    SUM(CASE WHEN h.purchase_type = 'OUTRIGHT' THEN h.stock_value END) AS stock_value_outright,
    SUM(CASE WHEN h.purchase_type = 'CONSIGNMENT' THEN h.stock_value END) AS stock_value_consignment,
    SUM(CASE WHEN h.purchase_type = 'OUTRIGHT' THEN h.stock_value_py END) AS stock_value_outright_py,
    SUM(CASE WHEN h.purchase_type = 'CONSIGNMENT' THEN h.stock_value_py END) AS stock_value_consignment_py
  FROM period AS p
  JOIN ${catalog}.${gold_schema}.fct_inventory_health_day AS h ON h.business_date = p.period_end
  GROUP BY p.month
),
store_flow AS (
  SELECT
    month,
    SUM(CASE WHEN purchase_type = 'OUTRIGHT' THEN sales_cost END) AS sales_cost_outright,
    SUM(CASE WHEN purchase_type = 'CONSIGNMENT' THEN sales_cost END) AS sales_cost_consignment,
    SUM(CASE WHEN purchase_type = 'OUTRIGHT' THEN sales_cost_py END) AS sales_cost_outright_py
  FROM ${catalog}.${gold_schema}.fct_inventory_health_day
  GROUP BY month
),
dc_stock AS (
  SELECT p.month, SUM(d.stock_value) AS stock_value_dc, SUM(d.stock_value_py) AS stock_value_dc_py
  FROM period AS p
  JOIN ${catalog}.${gold_schema}.fct_inventory_dc_stock_day AS d ON d.business_date = p.period_end
  GROUP BY p.month
),
gift AS (
  -- as-of day = the last day the gift card gold has for the month (not after the period end)
  SELECT p.month, SUM(g.closing_balance) AS gift_card_liability, SUM(g.closing_balance_py) AS gift_card_liability_py
  FROM period AS p
  JOIN (
    SELECT p2.month, MAX(g2.business_date) AS as_of
    FROM period AS p2
    JOIN ${catalog}.${gold_schema}.fct_sales_giftcard_day AS g2
      ON g2.business_date BETWEEN p2.month AND p2.period_end
    GROUP BY p2.month
  ) AS a ON a.month = p.month
  JOIN ${catalog}.${gold_schema}.fct_sales_giftcard_day AS g ON g.business_date = a.as_of
  GROUP BY p.month
)
SELECT
  p.month,
  CAST(p.days_in_period AS INT) AS days_in_period,
  CAST(CASE WHEN p.cogs_py IS NOT NULL THEN p.days_in_period END AS INT) AS days_in_period_py,
  CAST(p.cogs AS DECIMAL(18, 2)) AS cogs,
  CAST(p.cogs_py AS DECIMAL(18, 2)) AS cogs_py,
  CAST(ss.stock_value_outright AS DECIMAL(18, 2)) AS stock_value_outright,
  CAST(ss.stock_value_consignment AS DECIMAL(18, 2)) AS stock_value_consignment,
  CAST(dc.stock_value_dc AS DECIMAL(18, 2)) AS stock_value_dc,
  CAST(ss.stock_value_outright_py AS DECIMAL(18, 2)) AS stock_value_outright_py,
  CAST(ss.stock_value_consignment_py AS DECIMAL(18, 2)) AS stock_value_consignment_py,
  CAST(dc.stock_value_dc_py AS DECIMAL(18, 2)) AS stock_value_dc_py,
  CAST(sf.sales_cost_outright AS DECIMAL(18, 2)) AS sales_cost_outright,
  CAST(sf.sales_cost_consignment AS DECIMAL(18, 2)) AS sales_cost_consignment,
  CAST(sf.sales_cost_outright_py AS DECIMAL(18, 2)) AS sales_cost_outright_py,
  CAST(g.gift_card_liability AS DECIMAL(18, 2)) AS gift_card_liability,
  CAST(g.gift_card_liability_py AS DECIMAL(18, 2)) AS gift_card_liability_py,
  CAST(30 AS INT) AS payable_days_placeholder,
  p.is_current_month
FROM period AS p
LEFT JOIN store_stock AS ss ON ss.month = p.month
LEFT JOIN store_flow AS sf ON sf.month = p.month
LEFT JOIN dc_stock AS dc ON dc.month = p.month
LEFT JOIN gift AS g ON g.month = p.month
