-- Company P&L per month: the store P&L rolled up, plus the two lines that belong to
-- no store. Company level: no store, no region (all values confidential, see tables.yml).
--   store_operating_profit   = SUM(operating_profit_after_losses) of the store P&L
--                            = net_sales - cogs - store inventory losses - opex
--   dc_scrap_cost            = expired goods thrown away at distribution centres, at cost
--                              (inventory gold.fct_inventory_dc_stock_day)
--   rafaksi_received         = rafaksi settled by suppliers in the month, i.e. the money that
--                              arrived (merchandising gold.fct_merchandising_supplier_claim,
--                              by settled_month). Supplier compensation for promotion and
--                              markdown price adjustments, shown as income.
--   preopening_loss_cost     = inventory losses (shrink, damage, scrap) of a store in a month with no
--                              P&L row, i.e. stock that expired before the store opened (no sales
--                              that month); the store P&L has no row for it, so it is booked here
--   company_operating_profit = store_operating_profit - preopening_loss_cost - dc_scrap_cost
--                              + rafaksi_received
--   dc_manpower_cost         = DC labour cost (inbound and outbound) of the month, from scm gold
--                              fct_scm_productivity_day. It is the supply-chain cost this project can see:
--                              transport has no cost source (truck trips carry distance only) and DC rent is
--                              not ingested. It is NOT inside company_operating_profit (no double count).
--   company_profit_after_supply_chain = company_operating_profit - dc_manpower_cost
-- Net sales are the STORE channel (as in the store P&L); Retail Overview has the P&L with
-- the online channel (fct_retail_overview_pnl_month).
-- Months: every month of the store P&L, DC scrap or rafaksi received.
-- *_py: store lines are the store P&L's last year summed; DC scrap is the inventory fact's own
-- last year (same day one year earlier); rafaksi received is the same calendar month one year
-- earlier. DC scrap and rafaksi LY are 0 (not NULL) when the store P&L has a last year.
WITH store AS (
  SELECT
    month,
    SUM(net_sales) AS net_sales,
    SUM(cogs) AS cogs,
    SUM(gross_margin) AS gross_margin,
    SUM(inventory_loss_cost) AS store_loss_cost,
    SUM(opex) AS opex,
    SUM(operating_profit_after_losses) AS store_operating_profit,
    SUM(net_sales_py) AS net_sales_py,
    SUM(cogs_py) AS cogs_py,
    SUM(gross_margin_py) AS gross_margin_py,
    SUM(inventory_loss_cost_py) AS store_loss_cost_py,
    SUM(opex_py) AS opex_py,
    SUM(operating_profit_after_losses_py) AS store_operating_profit_py
  FROM ${catalog}.${gold_schema}.fct_finance_store_month
  GROUP BY month
),
dc AS (
  SELECT
    month,
    SUM(scrap_cost) AS dc_scrap_cost,
    SUM(scrap_cost_py) AS dc_scrap_cost_py
  FROM ${catalog}.${gold_schema}.fct_inventory_dc_stock_day
  GROUP BY month
),
preopening AS (
  SELECT
    l.month,
    SUM(l.shrink_cost + l.damage_cost + l.scrap_cost) AS preopening_loss_cost,
    SUM(
      COALESCE(l.shrink_cost_py, 0) + COALESCE(l.damage_cost_py, 0) + COALESCE(l.scrap_cost_py, 0)
    ) AS preopening_loss_cost_py
  FROM ${catalog}.${gold_schema}.fct_inventory_loss_day AS l
  LEFT ANTI JOIN ${catalog}.${gold_schema}.fct_finance_store_month AS g
    ON g.store_id = l.store_id AND g.month = l.month
  GROUP BY l.month
  HAVING SUM(l.shrink_cost + l.damage_cost + l.scrap_cost) <> 0
),
rafaksi AS (
  SELECT settled_month AS month, SUM(settled_amount) AS rafaksi_received
  FROM ${catalog}.${gold_schema}.fct_merchandising_supplier_claim
  WHERE settled_month IS NOT NULL
  GROUP BY settled_month
),
scm AS (
  SELECT month, SUM(manpower_cost) AS dc_manpower_cost
  FROM ${catalog}.${gold_schema}.fct_scm_productivity_day
  GROUP BY month
),
months AS (
  SELECT month FROM store
  UNION
  SELECT month FROM dc
  UNION
  SELECT month FROM preopening
  UNION
  SELECT month FROM rafaksi
),
joined AS (
  SELECT
    m.month,
    COALESCE(s.net_sales, 0) AS net_sales,
    COALESCE(s.cogs, 0) AS cogs,
    COALESCE(s.gross_margin, 0) AS gross_margin,
    COALESCE(s.store_loss_cost, 0) AS store_loss_cost,
    COALESCE(s.opex, 0) AS opex,
    COALESCE(s.store_operating_profit, 0) AS store_operating_profit,
    COALESCE(p.preopening_loss_cost, 0) AS preopening_loss_cost,
    COALESCE(d.dc_scrap_cost, 0) AS dc_scrap_cost,
    COALESCE(r.rafaksi_received, 0) AS rafaksi_received,
    COALESCE(m2.dc_manpower_cost, 0) AS dc_manpower_cost,
    s.net_sales_py,
    s.cogs_py,
    s.gross_margin_py,
    s.store_loss_cost_py,
    s.opex_py,
    s.store_operating_profit_py,
    CASE WHEN s.store_operating_profit_py IS NOT NULL THEN COALESCE(p.preopening_loss_cost_py, 0) END
      AS preopening_loss_cost_py,
    CASE WHEN s.store_operating_profit_py IS NOT NULL THEN COALESCE(d.dc_scrap_cost_py, 0) END
      AS dc_scrap_cost_py,
    CASE WHEN s.store_operating_profit_py IS NOT NULL THEN COALESCE(ly.rafaksi_received, 0) END
      AS rafaksi_received_py,
    CASE WHEN s.store_operating_profit_py IS NOT NULL THEN COALESCE(m2ly.dc_manpower_cost, 0) END
      AS dc_manpower_cost_py
  FROM months AS m
  LEFT JOIN store AS s ON s.month = m.month
  LEFT JOIN dc AS d ON d.month = m.month
  LEFT JOIN preopening AS p ON p.month = m.month
  LEFT JOIN rafaksi AS r ON r.month = m.month
  LEFT JOIN rafaksi AS ly ON ly.month = add_months(m.month, -12)
  LEFT JOIN scm AS m2 ON m2.month = m.month
  LEFT JOIN scm AS m2ly ON m2ly.month = add_months(m.month, -12)
)
SELECT
  month,
  CAST(net_sales AS DECIMAL(18, 2)) AS net_sales,
  CAST(cogs AS DECIMAL(18, 2)) AS cogs,
  CAST(gross_margin AS DECIMAL(18, 2)) AS gross_margin,
  CAST(store_loss_cost AS DECIMAL(18, 2)) AS store_loss_cost,
  CAST(opex AS DECIMAL(18, 2)) AS opex,
  CAST(store_operating_profit AS DECIMAL(18, 2)) AS store_operating_profit,
  CAST(preopening_loss_cost AS DECIMAL(18, 2)) AS preopening_loss_cost,
  CAST(dc_scrap_cost AS DECIMAL(18, 2)) AS dc_scrap_cost,
  CAST(rafaksi_received AS DECIMAL(18, 2)) AS rafaksi_received,
  CAST(store_operating_profit - preopening_loss_cost - dc_scrap_cost + rafaksi_received AS DECIMAL(18, 2))
    AS company_operating_profit,
  CAST(dc_manpower_cost AS DECIMAL(18, 2)) AS dc_manpower_cost,
  CAST(store_operating_profit - preopening_loss_cost - dc_scrap_cost + rafaksi_received - dc_manpower_cost
    AS DECIMAL(18, 2)) AS company_profit_after_supply_chain,
  CAST(net_sales_py AS DECIMAL(18, 2)) AS net_sales_py,
  CAST(cogs_py AS DECIMAL(18, 2)) AS cogs_py,
  CAST(gross_margin_py AS DECIMAL(18, 2)) AS gross_margin_py,
  CAST(store_loss_cost_py AS DECIMAL(18, 2)) AS store_loss_cost_py,
  CAST(opex_py AS DECIMAL(18, 2)) AS opex_py,
  CAST(store_operating_profit_py AS DECIMAL(18, 2)) AS store_operating_profit_py,
  CAST(preopening_loss_cost_py AS DECIMAL(18, 2)) AS preopening_loss_cost_py,
  CAST(dc_scrap_cost_py AS DECIMAL(18, 2)) AS dc_scrap_cost_py,
  CAST(rafaksi_received_py AS DECIMAL(18, 2)) AS rafaksi_received_py,
  CAST(
    store_operating_profit_py - preopening_loss_cost_py - dc_scrap_cost_py + rafaksi_received_py
    AS DECIMAL(18, 2)
  ) AS company_operating_profit_py,
  CAST(dc_manpower_cost_py AS DECIMAL(18, 2)) AS dc_manpower_cost_py,
  CAST(
    store_operating_profit_py - preopening_loss_cost_py - dc_scrap_cost_py + rafaksi_received_py
      - dc_manpower_cost_py AS DECIMAL(18, 2)
  ) AS company_profit_after_supply_chain_py,
  month = (SELECT MAX(month) FROM store) AS is_current_month
FROM joined
