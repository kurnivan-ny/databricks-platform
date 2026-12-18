# merchandising project

**Do our promotions, prices and range earn their keep?** Promotion sales, share and uplift,
markdowns, price changes, range breadth and GMROI per store, product and month, and the rafaksi
suppliers owe us for them (claimed, approved, settled, leakage), from the prices, promotions, range
and supplier claims in the Neon back office plus the till and stock data.

![Merchandising data flow](../../docs/diagrams/merchandising-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh merchandising dev deploy   # job, metric views, dashboard
bash scripts/bundle.sh merchandising dev run      # run merchandising_daily once
bash scripts/bundle.sh merchandising dev verify   # every dashboard query + governance
.venv/Scripts/python -m pytest projects/merchandising
```

Needs `core`, `sales_daily` and `inventory_daily` first: the job reads gold only:
`gold.fct_sales_product_day` (STORE channel), `gold.fct_inventory_stock_day` and
`gold.dim_store` / `gold.dim_product`.

## What runs

**Job `merchandising_daily`**: run by `retail_daily` after `scm_daily` (which follows `inventory_daily` and
`sales_daily`; own 06:50 schedule paused). Failures email the deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

Tables are prefixed with the project name: `merchandising_` / `fct_merchandising_`.

| Layer | Table | How it is written |
|---|---|---|
| bronze | `merchandising_price_history` | append by `created_at` (product, valid_from) |
| bronze | `merchandising_promotion_items` | append by `created_at` (item_id) |
| bronze | `merchandising_promotions`, `merchandising_assortment` | update by `updated_at` |
| bronze | `merchandising_supplier_claims`, `merchandising_rafaksi_terms`, `merchandising_product_terms` | update by `updated_at` (claim_id; supplier, claim type, valid_from; product, valid_from) |
| bronze | `merchandising_competitor_prices` | append by `created_at` (Monday, product, competitor) |
| bronze | `merchandising_otb_plan`, `merchandising_supplier_terms`, `merchandising_supplier_income` | update by `updated_at` (category, month; supplier, year; income_id) |
| silver | the same eleven | merge on keys, rejected rows to `ops.quarantine` |
| gold | `fct_merchandising_sales_day` | replace: the STORE sales of `fct_sales_product_day` per store, product and day plus list price, markdown, promo funding and closing stock, with last year (`*_py`) |
| gold | `fct_merchandising_promo_product_day` | replace: promotion days per store and product, units vs baseline |
| gold | `fct_merchandising_price_change` | replace: one row per shelf price change |
| gold | `fct_merchandising_assortment_month` | replace: listed, sold and stock per store, product and month, with last year |
| gold | `fct_merchandising_rafaksi_item` | replace: rafaksi per month, supplier and promotion or markdown product: entitlement, claimed, approved, rejected, settled, unclaimed (leakage), outstanding |
| gold | `fct_merchandising_rafaksi_month` | replace: the same per month, supplier and claim type, with last year (`*_py`) |
| gold | `fct_merchandising_supplier_claim` | replace: one row per claim with status, dates, days to settle and the ageing bucket of open claims; `settled_month` + `settled_amount` = rafaksi received per month (finance P&L) |
| gold | `fct_merchandising_product_month` | replace: product per month, chain-wide: sales and margin, stock ledger (opening, received, sold), ABC class, own brand, purchase type, new-product flag, with last year |
| gold | `fct_merchandising_category_month` | replace: category per month: open-to-buy budget, committed and received purchases at cost, halo units, with last year |
| gold | `fct_merchandising_competitor_week` | replace: weekly competitor price checks with our list price, price ratio, sales weight and KVI flag, with last year |
| gold | `fct_merchandising_vendor_month` | replace: supplier per month: sales, delivery (fill rate, on time), rafaksi, supplier income, back margin, agreed rebate terms, with last year |
| semantic | `merchandising_metrics`, `_promo_metrics`, `_range_metrics`, `_price_metrics`, `_rafaksi_metrics`, `_rafaksi_item_metrics`, `_claim_metrics`, `_product_metrics`, `_category_metrics`, `_competitor_metrics`, `_vendor_metrics` | all KPI formulas |

**Checks that stop the job:** every fact has rows; gross sales, net sales and cogs = the STORE
rows of `fct_sales_product_day`; promo net sales (sales-day and promotion facts) = the promoted
part of `fct_sales_product_day`; one price-change row per price history row; rafaksi claimed, approved and settled amounts and claim counts = the silver claims; the store part of the promotion entitlement = `promo_funding` of the promotion fact; promotion discounts in the rafaksi fact = `promo_discounts` of `fct_sales_product_day`; the product-month fact = the sales-day fact (units, net sales, cogs); vendor sales = the product-month fact and vendor delivery = `fct_scm_inbound_day`; back margin = silver supplier income + settled rafaksi; the open-to-buy budget = the silver plan; one competitor row per silver price check.

**Sales definitions.** Net sales, COGS and gross margin are the sales project's (after returns).
Promo share divides by sales before returns (gross − discounts, measure `sales_before_returns`).

**Rafaksi.** Supplier compensation for price adjustments (promotions and markdowns; not damaged
goods). Entitlement: PROMO = the promotion's supplier funding (`promo_funding` of the promotion
fact for stores, the same rule on online promoted sales); MARKDOWN = (list price - markdown price) x
units sold net of returns x the supplier's `support_pct` valid on the day, and 0 for consignment
products (`product_terms`; the supplier sets their price). Claims are made per promotion and per
markdown product once a month for the month before, and move SUBMITTED -> APPROVED or REJECTED ->
SETTLED (invoice deduction or credit note). Leakage = entitlement - claimed, counted from the 10th
of the next month, when the month's claims are due; recovery = settled / entitlement (recent
months are still settling). All amounts are confidential. Finance reads the rafaksi received from
`fct_merchandising_supplier_claim` (`SUM(settled_amount)` by `settled_month`).

**Baseline.** Promo uplift compares promotion days with the product's average units per day
in that store over the 28 days before the promotion (days under another promotion left out).
`forecast_baseline_units` in `fct_merchandising_promo_product_day` is the slot for the weekly forecast
of phase 9; the metric view already prefers it.

**Limits.** The source keeps only the current range row per store and product, so month-end
listing is rebuilt from it (only the latest list or delist is visible). Markdown amounts use
the list price in force times units sold (the sales gold has no line prices), so they are a day-level
approximation. Promotions are attributed from the calendar (deepest discount when they overlap),
not from the till. The markdown entitlement uses the price history drop (exact) while *Markdowns*
in the metric views approximates it from sales, so the two differ slightly. Gross margin after rafaksi
is not in this project: a claim belongs to a supplier and month, not to a store, so the P&L
(finance) takes the settled rafaksi. 

**Phase 13.4 (assortment, price, promo ROI, vendors, open-to-buy).** Definitions: [KPI definitions](../../docs/kpi-definitions.md#phase-134-assortment-price-promo-roi-vendors-and-open-to-buy). The new facts are chain-level (no store), so the region and store filters do not apply to their pages. Promo ROI uses the 28-day baseline (the forecast is per category and week, too coarse for a product baseline; `forecast_baseline_units` stays the slot). Elasticity is indicative (seasonality and promotions are not removed). Competitor prices are fictional checks at three competitors. Purchase values use the current unit cost.

## Dashboard *Merchandising & Pricing*

Same layout as *Sales & Store Performance* (global Filters page); see the
[dashboard guide](../../docs/dashboards.md).

| Page | Shows |
|---|---|
| Promotions | 6 KPI cards vs last year, promo sales and share trends, uplift by month, uplift heatmap, movers, uplift by product and mechanism, store and product scorecards |
| Pricing & range | 6 KPI cards (markdowns, margin, GMROI, listed SKUs), markdown and range trends, list price changes, markdowns by category, GMROI heatmap, store range scorecard |
| Rafaksi | 6 KPI cards (entitlement, settled, recovery, leakage, approval rate, days to settle), entitlement to cash table, unclaimed by supplier, recovery rate vs last year, leakage by month, open claims by age, claims by status, supplier scorecard, largest unclaimed items |
| Assortment & ABC | 6 KPI cards (net sales, sell-through, margin, own-brand share and margin, consignment share), sell-through and own-brand trends, net sales and products by ABC class, new-product index, GMROI by purchase type, category scorecard, top products |
| Price & competition | 6 KPI cards (KVI, weighted and simple price index, checks where we are dearer, price checks, markdown %), KVI index trend, index by competitor and category, elasticity, markdown sell-through and margin, price position and markdown scorecards |
| Promo ROI | 6 KPI cards (ROI, incremental margin, promo cost, halo, promo sales, funding), ROI by category and mechanism, incremental margin trend, halo by category, weakest promotions |
| Vendors & back margin | 6 KPI cards (back margin, back margin %, supplier income, fill rate, on-time, margin incl. back margin), income by type, back margin trend, back margin, fill rate and on-time by supplier, vendor scorecard |
| Open-to-buy | 6 KPI cards (budget, committed, remaining, used, received, received share), budget vs purchases, budget used trend, used and remaining by category, category scorecard |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month (last 3 complete months), region, store, category, supplier, month status (*Closed
month*). List price changes and rafaksi are chain-wide: region and store do not filter them (category does not filter rafaksi either).

## KPIs

Formulas: [KPI definitions](../../docs/kpi-definitions.md#merchandising-kpis-metric-views-merchandising_).
Every KPI except promo uplift and price changes also has last year (`*_py`) and a change.

## Access (PROD)

`region` limits rows to your regions. Markdown amount and %, supplier funding, COGS, margin,
GMROI, stock value, promo incremental margin and cost, supplier income, back margin and open-to-buy budgets and purchases (also their `_py` columns) are **confidential**: empty without cost
access. Every rafaksi amount (entitlement, claimed, approved, settled, unclaimed, outstanding) is
confidential too; claim counts, approval rate and days to settle stay visible. Promo sales,
share and uplift stay visible.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
