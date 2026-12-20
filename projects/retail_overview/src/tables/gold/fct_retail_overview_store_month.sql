-- Store health score and the cross-domain KPIs per physical store and month (phase 10, Retail Overview).
-- One wide fact that joins what the domains already built; nothing is re-measured:
--   P&L, budget, LY       finance   fct_finance_store_month (net sales, gross margin after losses, operating profit)
--   availability, losses  inventory fct_inventory_loss_day (in-stock days, shrink + damage + scrap at retail, like-for-like LY)
--   stock value          inventory fct_inventory_stock_day (month-end stock value at cost, stores only)
--   NPS                   crm       fct_crm_nps_month
--   audits                store_ops fct_store_ops_audit_month
--   staffing gap          store_ops fct_store_ops_staffing_hour (hours short of the required hours)
--   cash counts           store_ops fct_store_ops_cash_cashier_month
--   voids                 sales     fct_sales_void_day
--   forecast error        forecasting fct_forecasting_accuracy_week (STORE channel, 1 week ahead)
-- Additive columns only (ratios are made in the metric view as ratios of sums), plus the health score:
-- eight components, each scored 0-100 (100 x clamp((value - floor) / (target - floor)), floor and target
-- from the target table, direction implied by their order), and the score = the weighted average of the
-- components that exist that month (a store with no audit yet is scored on the other seven, so the weights
-- are re-normalised). Targets, floors and weights are PLACEHOLDERS in src/targets/kpi_targets.yml
-- (gold.retail_overview_kpi_target); a month takes the row of the latest period that covers it.
-- The score is an index (0-100), not an amount: it is visible without cost access. The margin component
-- (score_gm_after_losses) is derived from confidential cost and is masked like the cost columns.
-- *_py columns come from the source facts' own like-for-like last year (same days, 364 days earlier);
-- they are NULL when the store had no sales last year. Audit, staffing and cash have no last year.
-- Scope: the stores of the finance store P&L (physical stores with sales); the online store is not a store.
WITH fin AS (
  SELECT * FROM ${catalog}.${gold_schema}.fct_finance_store_month
),
comparable AS (
  SELECT store_id, month, is_comparable
  FROM ${catalog}.${gold_schema}.fct_sales_store_month
),
availability AS (
  SELECT
    store_id,
    month,
    COUNT(1) AS item_days,
    SUM(CASE WHEN is_in_stock THEN 1 ELSE 0 END) AS in_stock_days,
    COUNT(is_in_stock_py) AS item_days_py,
    SUM(CASE WHEN is_in_stock_py THEN 1 ELSE 0 END) AS in_stock_days_py,
    SUM(shrink_retail + damage_retail + scrap_retail) AS loss_retail,
    SUM(shrink_retail_py + damage_retail_py + scrap_retail_py) AS loss_retail_py
  FROM ${catalog}.${gold_schema}.fct_inventory_loss_day
  GROUP BY store_id, month
),
stock AS (
  SELECT s.store_id, s.month, SUM(s.stock_value) AS stock_value
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day AS s
  JOIN (
    SELECT month, MAX(business_date) AS business_date
    FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
    GROUP BY month
  ) AS d ON d.month = s.month AND d.business_date = s.business_date
  GROUP BY s.store_id, s.month
),
nps AS (
  SELECT
    store_id,
    month,
    SUM(responses) AS nps_responses,
    SUM(promoters) AS nps_promoters,
    SUM(detractors) AS nps_detractors,
    SUM(responses_py) AS nps_responses_py,
    SUM(promoters_py) AS nps_promoters_py,
    SUM(detractors_py) AS nps_detractors_py
  FROM ${catalog}.${gold_schema}.fct_crm_nps_month
  GROUP BY store_id, month
),
audit AS (
  SELECT
    store_id,
    month,
    SUM(audits) AS audits,
    SUM(score_points) AS audit_points,
    SUM(below_target) AS audits_below_target
  FROM ${catalog}.${gold_schema}.fct_store_ops_audit_month
  GROUP BY store_id, month
),
staffing AS (
  SELECT
    store_id,
    month,
    SUM(required_staff_hours) AS required_staff_hours,
    SUM(under_gap_hours) AS under_gap_hours
  FROM ${catalog}.${gold_schema}.fct_store_ops_staffing_hour
  GROUP BY store_id, month
),
cash AS (
  SELECT
    store_id,
    month,
    SUM(counts_done) AS cash_counts,
    SUM(short_counts) AS short_counts,
    SUM(cash_short_amount) AS cash_short_amount,
    SUM(cash_expected) AS cash_expected
  FROM ${catalog}.${gold_schema}.fct_store_ops_cash_cashier_month
  GROUP BY store_id, month
),
voids AS (
  SELECT
    store_id,
    month,
    SUM(voids) AS voids,
    SUM(receipts) AS void_receipts,
    SUM(voids_py) AS voids_py,
    SUM(receipts_py) AS void_receipts_py
  FROM ${catalog}.${gold_schema}.fct_sales_void_day
  GROUP BY store_id, month
),
forecast AS (
  SELECT
    store_id,
    CAST(date_trunc('MONTH', target_week) AS DATE) AS month,
    SUM(actual_units) AS fc_actual_units,
    SUM(abs_error) AS fc_abs_error
  FROM ${catalog}.${gold_schema}.fct_forecasting_accuracy_week
  WHERE channel = 'STORE' AND horizon_weeks = 1
  GROUP BY store_id, CAST(date_trunc('MONTH', target_week) AS DATE)
),
-- the target row of the latest period that covers each month, one column per KPI
cfg AS (
  SELECT m.month, t.kpi_name, t.target_value, t.health_weight, t.health_floor
  FROM (SELECT DISTINCT month FROM fin) AS m
  JOIN ${catalog}.${gold_schema}.retail_overview_kpi_target AS t
    ON t.scope = 'store' AND m.month BETWEEN t.period_start AND t.period_end
  QUALIFY ROW_NUMBER() OVER (PARTITION BY m.month, t.kpi_name ORDER BY t.period_start DESC) = 1
),
cfg_month AS (
  SELECT
    month,
    MAX(CASE WHEN kpi_name = 'sales_growth_vs_ly' THEN target_value END) AS sales_growth_vs_ly_target,
    MAX(CASE WHEN kpi_name = 'gm_after_losses_rate' THEN target_value END) AS gm_after_losses_rate_target,
    MAX(CASE WHEN kpi_name = 'availability' THEN target_value END) AS availability_target,
    MAX(CASE WHEN kpi_name = 'shrink_scrap_rate' THEN target_value END) AS shrink_scrap_rate_target,
    MAX(CASE WHEN kpi_name = 'nps' THEN target_value END) AS nps_target,
    MAX(CASE WHEN kpi_name = 'audit_score' THEN target_value END) AS audit_score_target,
    MAX(CASE WHEN kpi_name = 'staffing_gap_rate' THEN target_value END) AS staffing_gap_rate_target,
    MAX(CASE WHEN kpi_name = 'short_count_rate' THEN target_value END) AS short_count_rate_target,
    MAX(CASE WHEN kpi_name = 'void_rate' THEN target_value END) AS void_rate_target,
    MAX(CASE WHEN kpi_name = 'store_health_score' THEN target_value END) AS store_health_score_target,
    MAX(CASE WHEN kpi_name = 'store_dio_days' THEN target_value END) AS store_dio_days_target,
    MAX(CASE WHEN kpi_name = 'forecast_accuracy' THEN target_value END) AS forecast_accuracy_target,
    MAX(CASE WHEN kpi_name = 'sales_growth_vs_ly' THEN health_weight END) AS w_sales_growth,
    MAX(CASE WHEN kpi_name = 'sales_growth_vs_ly' THEN health_floor END) AS floor_sales_growth,
    MAX(CASE WHEN kpi_name = 'gm_after_losses_rate' THEN health_weight END) AS w_gm_after_losses,
    MAX(CASE WHEN kpi_name = 'gm_after_losses_rate' THEN health_floor END) AS floor_gm_after_losses,
    MAX(CASE WHEN kpi_name = 'availability' THEN health_weight END) AS w_availability,
    MAX(CASE WHEN kpi_name = 'availability' THEN health_floor END) AS floor_availability,
    MAX(CASE WHEN kpi_name = 'shrink_scrap_rate' THEN health_weight END) AS w_shrink_scrap,
    MAX(CASE WHEN kpi_name = 'shrink_scrap_rate' THEN health_floor END) AS floor_shrink_scrap,
    MAX(CASE WHEN kpi_name = 'nps' THEN health_weight END) AS w_nps,
    MAX(CASE WHEN kpi_name = 'nps' THEN health_floor END) AS floor_nps,
    MAX(CASE WHEN kpi_name = 'audit_score' THEN health_weight END) AS w_audit,
    MAX(CASE WHEN kpi_name = 'audit_score' THEN health_floor END) AS floor_audit,
    MAX(CASE WHEN kpi_name = 'staffing_gap_rate' THEN health_weight END) AS w_staffing,
    MAX(CASE WHEN kpi_name = 'staffing_gap_rate' THEN health_floor END) AS floor_staffing,
    MAX(CASE WHEN kpi_name = 'short_count_rate' THEN health_weight END) AS w_cash,
    MAX(CASE WHEN kpi_name = 'short_count_rate' THEN health_floor END) AS floor_cash
  FROM cfg
  GROUP BY month
),
joined AS (
  SELECT
    f.store_id,
    f.month,
    f.region,
    f.trading_days,
    COALESCE(c.is_comparable, false) AS is_comparable,
    f.is_current_month,
    f.net_sales,
    f.net_sales_py,
    f.budget_net_sales,
    f.cogs,
    f.gross_margin_after_losses,
    f.gross_margin_after_losses_py,
    f.operating_profit_after_losses,
    f.operating_profit_after_losses_py,
    CAST(st.stock_value AS DECIMAL(18, 2)) AS stock_value,
    CAST(st.stock_value * f.trading_days AS DECIMAL(32, 2)) AS stock_value_days,
    a.item_days,
    a.in_stock_days,
    CASE WHEN a.item_days_py > 0 THEN a.item_days_py END AS item_days_py,
    CASE WHEN a.item_days_py > 0 THEN a.in_stock_days_py END AS in_stock_days_py,
    a.loss_retail,
    a.loss_retail_py,
    n.nps_responses,
    n.nps_promoters,
    n.nps_detractors,
    n.nps_responses_py,
    n.nps_promoters_py,
    n.nps_detractors_py,
    u.audits,
    u.audit_points,
    u.audits_below_target,
    sf.required_staff_hours,
    sf.under_gap_hours,
    ca.cash_counts,
    ca.short_counts,
    CAST(ca.cash_short_amount AS DECIMAL(18, 2)) AS cash_short_amount,
    CAST(ca.cash_expected AS DECIMAL(18, 2)) AS cash_expected,
    v.voids,
    v.void_receipts,
    v.voids_py,
    v.void_receipts_py,
    fc.fc_actual_units,
    fc.fc_abs_error,
    g.*  EXCEPT (month)
  FROM fin AS f
  LEFT JOIN comparable AS c ON c.store_id = f.store_id AND c.month = f.month
  LEFT JOIN availability AS a ON a.store_id = f.store_id AND a.month = f.month
  LEFT JOIN stock AS st ON st.store_id = f.store_id AND st.month = f.month
  LEFT JOIN nps AS n ON n.store_id = f.store_id AND n.month = f.month
  LEFT JOIN audit AS u ON u.store_id = f.store_id AND u.month = f.month
  LEFT JOIN staffing AS sf ON sf.store_id = f.store_id AND sf.month = f.month
  LEFT JOIN cash AS ca ON ca.store_id = f.store_id AND ca.month = f.month
  LEFT JOIN voids AS v ON v.store_id = f.store_id AND v.month = f.month
  LEFT JOIN forecast AS fc ON fc.store_id = f.store_id AND fc.month = f.month
  LEFT JOIN cfg_month AS g ON g.month = f.month
),
valued AS (
  SELECT
    *,
  CASE WHEN net_sales_py > 0 THEN CAST(net_sales AS DOUBLE) / CAST(net_sales_py AS DOUBLE) - 1 END AS v_sales_growth,
  CAST(gross_margin_after_losses AS DOUBLE) / NULLIF(CAST(net_sales AS DOUBLE), 0) AS v_gm_after_losses,
  CAST(in_stock_days AS DOUBLE) / NULLIF(item_days, 0) AS v_availability,
  CAST(loss_retail AS DOUBLE) / NULLIF(CAST(net_sales AS DOUBLE), 0) AS v_shrink_scrap,
  CASE WHEN nps_responses >= 10 THEN 100.0 * (nps_promoters - nps_detractors) / nps_responses END AS v_nps,
  CAST(audit_points AS DOUBLE) / NULLIF(audits, 0) AS v_audit,
  under_gap_hours / NULLIF(required_staff_hours, 0) AS v_staffing,
  CAST(short_counts AS DOUBLE) / NULLIF(cash_counts, 0) AS v_cash
  FROM joined
),
scored AS (
  SELECT
    *,
  CASE WHEN v_sales_growth IS NULL OR w_sales_growth IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_sales_growth - floor_sales_growth) / NULLIF(sales_growth_vs_ly_target - floor_sales_growth, 0)))
  END AS score_sales_growth_raw,
  CASE WHEN v_gm_after_losses IS NULL OR w_gm_after_losses IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_gm_after_losses - floor_gm_after_losses) / NULLIF(gm_after_losses_rate_target - floor_gm_after_losses, 0)))
  END AS score_gm_after_losses_raw,
  CASE WHEN v_availability IS NULL OR w_availability IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_availability - floor_availability) / NULLIF(availability_target - floor_availability, 0)))
  END AS score_availability_raw,
  CASE WHEN v_shrink_scrap IS NULL OR w_shrink_scrap IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_shrink_scrap - floor_shrink_scrap) / NULLIF(shrink_scrap_rate_target - floor_shrink_scrap, 0)))
  END AS score_shrink_scrap_raw,
  CASE WHEN v_nps IS NULL OR w_nps IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_nps - floor_nps) / NULLIF(nps_target - floor_nps, 0)))
  END AS score_nps_raw,
  CASE WHEN v_audit IS NULL OR w_audit IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_audit - floor_audit) / NULLIF(audit_score_target - floor_audit, 0)))
  END AS score_audit_raw,
  CASE WHEN v_staffing IS NULL OR w_staffing IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_staffing - floor_staffing) / NULLIF(staffing_gap_rate_target - floor_staffing, 0)))
  END AS score_staffing_raw,
  CASE WHEN v_cash IS NULL OR w_cash IS NULL THEN NULL
       ELSE 100.0 * LEAST(1.0, GREATEST(0.0, (v_cash - floor_cash) / NULLIF(short_count_rate_target - floor_cash, 0)))
  END AS score_cash_raw
  FROM valued
)
SELECT
  store_id,
  month,
  region,
  trading_days,
  is_comparable,
  is_current_month,
  net_sales,
  net_sales_py,
  budget_net_sales,
  cogs,
  gross_margin_after_losses,
  gross_margin_after_losses_py,
  operating_profit_after_losses,
  operating_profit_after_losses_py,
  stock_value,
  stock_value_days,
  item_days,
  in_stock_days,
  item_days_py,
  in_stock_days_py,
  loss_retail,
  loss_retail_py,
  nps_responses,
  nps_promoters,
  nps_detractors,
  nps_responses_py,
  nps_promoters_py,
  nps_detractors_py,
  audits,
  audit_points,
  audits_below_target,
  required_staff_hours,
  under_gap_hours,
  cash_counts,
  short_counts,
  cash_short_amount,
  cash_expected,
  voids,
  void_receipts,
  voids_py,
  void_receipts_py,
  fc_actual_units,
  fc_abs_error,
  CAST(ROUND(score_sales_growth_raw, 2) AS DECIMAL(5, 2)) AS score_sales_growth,
  CAST(ROUND(score_gm_after_losses_raw, 2) AS DECIMAL(5, 2)) AS score_gm_after_losses,
  CAST(ROUND(score_availability_raw, 2) AS DECIMAL(5, 2)) AS score_availability,
  CAST(ROUND(score_shrink_scrap_raw, 2) AS DECIMAL(5, 2)) AS score_shrink_scrap,
  CAST(ROUND(score_nps_raw, 2) AS DECIMAL(5, 2)) AS score_nps,
  CAST(ROUND(score_audit_raw, 2) AS DECIMAL(5, 2)) AS score_audit,
  CAST(ROUND(score_staffing_raw, 2) AS DECIMAL(5, 2)) AS score_staffing,
  CAST(ROUND(score_cash_raw, 2) AS DECIMAL(5, 2)) AS score_cash,
  CAST(ROUND(
    (COALESCE(w_sales_growth * score_sales_growth_raw, 0) + COALESCE(w_gm_after_losses * score_gm_after_losses_raw, 0) + COALESCE(w_availability * score_availability_raw, 0) + COALESCE(w_shrink_scrap * score_shrink_scrap_raw, 0) + COALESCE(w_nps * score_nps_raw, 0) + COALESCE(w_audit * score_audit_raw, 0) + COALESCE(w_staffing * score_staffing_raw, 0) + COALESCE(w_cash * score_cash_raw, 0)) / NULLIF(CASE WHEN score_sales_growth_raw IS NOT NULL THEN w_sales_growth ELSE 0 END + CASE WHEN score_gm_after_losses_raw IS NOT NULL THEN w_gm_after_losses ELSE 0 END + CASE WHEN score_availability_raw IS NOT NULL THEN w_availability ELSE 0 END + CASE WHEN score_shrink_scrap_raw IS NOT NULL THEN w_shrink_scrap ELSE 0 END + CASE WHEN score_nps_raw IS NOT NULL THEN w_nps ELSE 0 END + CASE WHEN score_audit_raw IS NOT NULL THEN w_audit ELSE 0 END + CASE WHEN score_staffing_raw IS NOT NULL THEN w_staffing ELSE 0 END + CASE WHEN score_cash_raw IS NOT NULL THEN w_cash ELSE 0 END, 0), 2
  ) AS DECIMAL(5, 2)) AS health_score,
  CAST(CASE WHEN score_sales_growth_raw IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN score_gm_after_losses_raw IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN score_availability_raw IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN score_shrink_scrap_raw IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN score_nps_raw IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN score_audit_raw IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN score_staffing_raw IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN score_cash_raw IS NOT NULL THEN 1 ELSE 0 END AS INT) AS components_scored,
  sales_growth_vs_ly_target,
  gm_after_losses_rate_target,
  availability_target,
  shrink_scrap_rate_target,
  nps_target,
  audit_score_target,
  staffing_gap_rate_target,
  short_count_rate_target,
  void_rate_target,
  store_health_score_target,
  store_dio_days_target,
  forecast_accuracy_target
FROM scored
