-- Company P&L per month WITH the online line (phase 10). Finance's company P&L
-- (fct_finance_company_month) covers the physical stores and the two lines that belong to no store (DC
-- scrap, rafaksi received); online sales are not in it (the store P&L reads the STORE channel only). This
-- fact starts from that company P&L, unchanged, and adds the online channel from sales gold:
--   net_sales_online   net sales of every ONLINE receipt (store-fulfilled and the virtual store S900)
--                      (sales fct_sales_store_day, channel ONLINE; the same figure as ONLINE in
--                      fct_sales_channel_month, which a quality check compares)
--   cogs_online        cost of those sales (the same COGS definition as the store channel)
--   pick_pack_cost     estimated DC picking and packing labour of the online orders (scm
--                      fct_scm_online_cost_month). It is the only online cost the data holds: there is no
--                      courier, packaging, payment-fee or online marketing cost, and online losses (stock is
--                      pooled with the stores) are not split out. So the online line is a contribution
--                      BEFORE delivery and marketing, not a full channel profit.
--   online_contribution = net_sales_online - cogs_online - pick_pack_cost
--   company_operating_profit_incl_online = finance's company_operating_profit + online_contribution
--   profit_after_supply_chain_incl_online = that - (DC labour of finance - pick_pack_cost): the online
--                      pick and pack labour is part of the DC labour that finance already deducts for the
--                      profit after supply chain, so it is taken out of it once, not twice.
-- Store lines are finance's (like-for-like last year included). Online last year is the same calendar days
-- one year earlier, like the store lines, and is NULL when there was no online sale then (the totals
-- count it as 0). The online
-- contribution and the profit including online have no last year (the pick and pack cost has no
-- like-for-like basis). Every amount is confidential, like the finance company P&L.
WITH online AS (
  SELECT
    CAST(date_trunc('MONTH', business_date) AS DATE) AS month,
    MAX(business_date) AS last_date,
    SUM(net_sales) AS net_sales,
    SUM(cogs) AS sold_goods
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
  WHERE channel = 'ONLINE'
  GROUP BY CAST(date_trunc('MONTH', business_date) AS DATE)
),
online_py AS (
  SELECT
    o.month,
    SUM(d.net_sales) AS net_sales_py,
    SUM(d.cogs) AS sold_goods_py
  FROM online AS o
  JOIN ${catalog}.${gold_schema}.fct_sales_store_day AS d
    ON d.channel = 'ONLINE' AND d.business_date BETWEEN add_months(o.month, -12) AND add_months(o.last_date, -12)
  GROUP BY o.month
),
pick_pack AS (
  SELECT month, SUM(est_pick_pack_cost) AS pick_pack_cost
  FROM ${catalog}.${gold_schema}.fct_scm_online_cost_month
  GROUP BY month
),
base AS (
  SELECT
    c.month,
    c.is_current_month,
    c.net_sales AS net_sales_store,
    COALESCE(o.net_sales, 0) AS net_sales_online,
    c.sold_goods AS cogs_store,
    COALESCE(o.sold_goods, 0) AS cogs_online,
    c.gross_margin AS gross_margin_store,
    c.store_loss_cost,
    c.opex,
    c.store_operating_profit,
    c.preopening_loss_cost,
    c.dc_scrap_cost,
    c.rafaksi_received,
    c.company_operating_profit,
    c.dc_manpower_cost,
    COALESCE(p.pick_pack_cost, 0) AS pick_pack_cost,
    c.net_sales_py AS net_sales_store_py,
    CASE WHEN c.net_sales_py IS NOT NULL THEN op.net_sales_py END AS net_sales_online_py,
    CASE WHEN c.net_sales_py IS NOT NULL THEN op.sold_goods_py END AS sold_goods_online_py,
    c.gross_margin_py AS gross_margin_store_py,
    c.store_operating_profit_py,
    c.company_operating_profit_py
  FROM ${catalog}.${gold_schema}.fct_finance_company_month AS c
  LEFT JOIN online AS o ON o.month = c.month
  LEFT JOIN online_py AS op ON op.month = c.month
  LEFT JOIN pick_pack AS p ON p.month = c.month
)
SELECT
  month,
  is_current_month,
  CAST(net_sales_store AS DECIMAL(18, 2)) AS net_sales_store,
  CAST(net_sales_online AS DECIMAL(18, 2)) AS net_sales_online,
  CAST(net_sales_store + net_sales_online AS DECIMAL(18, 2)) AS net_sales_total,
  CAST(cogs_store AS DECIMAL(18, 2)) AS cogs_store,
  CAST(cogs_online AS DECIMAL(18, 2)) AS cogs_online,
  CAST(gross_margin_store AS DECIMAL(18, 2)) AS gross_margin_store,
  CAST(net_sales_online - cogs_online AS DECIMAL(18, 2)) AS gross_margin_online,
  CAST(gross_margin_store + net_sales_online - cogs_online AS DECIMAL(18, 2)) AS gross_margin_total,
  CAST(store_loss_cost AS DECIMAL(18, 2)) AS store_loss_cost,
  CAST(opex AS DECIMAL(18, 2)) AS opex,
  CAST(store_operating_profit AS DECIMAL(18, 2)) AS store_operating_profit,
  CAST(preopening_loss_cost AS DECIMAL(18, 2)) AS preopening_loss_cost,
  CAST(dc_scrap_cost AS DECIMAL(18, 2)) AS dc_scrap_cost,
  CAST(rafaksi_received AS DECIMAL(18, 2)) AS rafaksi_received,
  CAST(company_operating_profit AS DECIMAL(18, 2)) AS company_operating_profit,
  CAST(pick_pack_cost AS DECIMAL(18, 2)) AS pick_pack_cost,
  CAST(net_sales_online - cogs_online - pick_pack_cost AS DECIMAL(18, 2)) AS online_contribution,
  CAST(company_operating_profit + net_sales_online - cogs_online - pick_pack_cost AS DECIMAL(18, 2))
    AS company_operating_profit_incl_online,
  CAST(dc_manpower_cost AS DECIMAL(18, 2)) AS dc_manpower_cost,
  CAST(
    company_operating_profit + net_sales_online - cogs_online - pick_pack_cost
      - (dc_manpower_cost - pick_pack_cost) AS DECIMAL(18, 2)
  ) AS profit_after_supply_chain_incl_online,
  CAST(net_sales_store_py AS DECIMAL(18, 2)) AS net_sales_store_py,
  CAST(net_sales_online_py AS DECIMAL(18, 2)) AS net_sales_online_py,
  CAST(net_sales_store_py + COALESCE(net_sales_online_py, 0) AS DECIMAL(18, 2)) AS net_sales_total_py,
  CAST(gross_margin_store_py AS DECIMAL(18, 2)) AS gross_margin_store_py,
  CAST(net_sales_online_py - sold_goods_online_py AS DECIMAL(18, 2)) AS gross_margin_online_py,
  CAST(gross_margin_store_py + COALESCE(net_sales_online_py - sold_goods_online_py, 0) AS DECIMAL(18, 2))
    AS gross_margin_total_py,
  CAST(store_operating_profit_py AS DECIMAL(18, 2)) AS store_operating_profit_py,
  CAST(company_operating_profit_py AS DECIMAL(18, 2)) AS company_operating_profit_py
FROM base
