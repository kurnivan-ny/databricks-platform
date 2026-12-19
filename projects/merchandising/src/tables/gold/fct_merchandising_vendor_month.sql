-- Vendor scorecard per supplier and month (chain level: no store, no region): what the supplier
-- sells and earns us, how well it delivers and what it pays back.
--   * Sales and margin: fct_merchandising_product_month rolled up to the supplier of the product's
--     brand (units, net sales, cogs, average stock value at cost).
--   * Delivery: fct_scm_inbound_day by PO month and supplier - closed (goods-received) PO lines,
--     lines on time, lines in full, lines on time and in full, quantity ordered and received on the
--     closed lines. Fill rate = received_qty / po_qty_closed.
--   * Rafaksi (price-adjustment compensation, claims): entitlement of due months, claimed and
--     settled amounts from fct_merchandising_rafaksi_month (all claim types, by the month the
--     claim covers). Only read here, never re-derived.
--   * Supplier income (back margin outside the selling margin, silver merchandising_supplier_income,
--     never rafaksi): the invoices by the month their period ends - listing fees, display fees,
--     volume rebates; income_settled_amount = the part already settled.
--   * back_margin_amount = income_amount + settled_amount (settled rafaksi): total back margin,
--     with no overlap because supplier income never contains rafaksi.
--   * Agreed terms of the year (silver supplier_terms): rebate_pct and rebate_threshold (the
--     quarterly purchases at cost above which the rebate applies), constant across the months of
--     a year; NULL when no terms exist for the year.
-- *_py (last year, same supplier, same month) are added by the table builder.
WITH latest AS (
  SELECT MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
sales AS (
  SELECT
    month,
    supplier_id,
    SUM(units_sold) AS units_sold,
    SUM(net_sales) AS net_sales,
    SUM(cogs) AS cogs,
    SUM(stock_value_avg) AS stock_value_avg
  FROM ${catalog}.${gold_schema}.fct_merchandising_product_month
  WHERE supplier_id IS NOT NULL
  GROUP BY month, supplier_id
),
delivery AS (
  SELECT
    month,
    supplier_id,
    SUM(closed_lines) AS closed_lines,
    SUM(on_time_lines) AS on_time_lines,
    SUM(in_full_lines) AS in_full_lines,
    SUM(otif_lines) AS otif_lines,
    SUM(po_qty_closed) AS po_qty_closed,
    SUM(received_qty) AS received_qty
  FROM ${catalog}.${gold_schema}.fct_scm_inbound_day
  GROUP BY month, supplier_id
),
rafaksi AS (
  SELECT
    month,
    supplier_id,
    SUM(due_entitlement_amount) AS due_entitlement_amount,
    SUM(claimed_amount) AS claimed_amount,
    SUM(settled_amount) AS settled_amount
  FROM ${catalog}.${gold_schema}.fct_merchandising_rafaksi_month
  GROUP BY month, supplier_id
),
income AS (
  SELECT
    CAST(date_trunc('MONTH', period_end) AS DATE) AS month,
    supplier_id,
    SUM(CASE WHEN income_type = 'LISTING_FEE' THEN amount ELSE 0 END) AS listing_fee_amount,
    SUM(CASE WHEN income_type = 'DISPLAY_FEE' THEN amount ELSE 0 END) AS display_fee_amount,
    SUM(CASE WHEN income_type = 'VOLUME_REBATE' THEN amount ELSE 0 END) AS volume_rebate_amount,
    SUM(amount) AS income_amount,
    SUM(CASE WHEN status = 'SETTLED' THEN amount ELSE 0 END) AS income_settled_amount
  FROM ${catalog}.${silver_schema}.merchandising_supplier_income
  GROUP BY CAST(date_trunc('MONTH', period_end) AS DATE), supplier_id
),
spine AS (
  SELECT month, supplier_id FROM sales
  UNION
  SELECT month, supplier_id FROM delivery
  UNION
  SELECT month, supplier_id FROM rafaksi
  UNION
  SELECT month, supplier_id FROM income
)
SELECT
  k.month,
  k.supplier_id,
  CAST(COALESCE(s.units_sold, 0) AS BIGINT) AS units_sold,
  CAST(COALESCE(s.net_sales, 0) AS DECIMAL(18, 2)) AS net_sales,
  CAST(COALESCE(s.cogs, 0) AS DECIMAL(18, 2)) AS cogs,
  CAST(COALESCE(s.stock_value_avg, 0) AS DECIMAL(18, 2)) AS stock_value_avg,
  CAST(COALESCE(d.closed_lines, 0) AS BIGINT) AS closed_lines,
  CAST(COALESCE(d.on_time_lines, 0) AS BIGINT) AS on_time_lines,
  CAST(COALESCE(d.in_full_lines, 0) AS BIGINT) AS in_full_lines,
  CAST(COALESCE(d.otif_lines, 0) AS BIGINT) AS otif_lines,
  CAST(COALESCE(d.po_qty_closed, 0) AS BIGINT) AS po_qty_closed,
  CAST(COALESCE(d.received_qty, 0) AS BIGINT) AS received_qty,
  CAST(COALESCE(r.due_entitlement_amount, 0) AS DECIMAL(18, 2)) AS due_entitlement_amount,
  CAST(COALESCE(r.claimed_amount, 0) AS DECIMAL(18, 2)) AS claimed_amount,
  CAST(COALESCE(r.settled_amount, 0) AS DECIMAL(18, 2)) AS settled_amount,
  CAST(COALESCE(i.listing_fee_amount, 0) AS DECIMAL(18, 2)) AS listing_fee_amount,
  CAST(COALESCE(i.display_fee_amount, 0) AS DECIMAL(18, 2)) AS display_fee_amount,
  CAST(COALESCE(i.volume_rebate_amount, 0) AS DECIMAL(18, 2)) AS volume_rebate_amount,
  CAST(COALESCE(i.income_amount, 0) AS DECIMAL(18, 2)) AS income_amount,
  CAST(COALESCE(i.income_settled_amount, 0) AS DECIMAL(18, 2)) AS income_settled_amount,
  CAST(COALESCE(i.income_amount, 0) + COALESCE(r.settled_amount, 0) AS DECIMAL(18, 2)) AS back_margin_amount,
  t.rebate_pct AS agreed_rebate_pct,
  t.rebate_threshold,
  k.month = DATE_TRUNC('MONTH', l.latest_date) AS is_current_month
FROM spine AS k
CROSS JOIN latest AS l
LEFT JOIN sales AS s ON s.month = k.month AND s.supplier_id = k.supplier_id
LEFT JOIN delivery AS d ON d.month = k.month AND d.supplier_id = k.supplier_id
LEFT JOIN rafaksi AS r ON r.month = k.month AND r.supplier_id = k.supplier_id
LEFT JOIN income AS i ON i.month = k.month AND i.supplier_id = k.supplier_id
LEFT JOIN ${catalog}.${silver_schema}.merchandising_supplier_terms AS t
  ON t.supplier_id = k.supplier_id AND t.year = year(k.month)
