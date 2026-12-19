# merchandising project

**Do our promotions, prices and range earn their keep?** Promotion sales and uplift, markdowns, price
changes, range, GMROI, competitor prices, promo ROI, vendor terms, open-to-buy and the **rafaksi** (supplier
compensation for price adjustments) suppliers owe us. Dashboard: **Merchandising & Pricing**.

![Merchandising data flow](../../docs/diagrams/merchandising-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh merchandising dev deploy
bash scripts/bundle.sh merchandising dev run      # merchandising_daily
bash scripts/bundle.sh merchandising dev verify
.venv/Scripts/python -m pytest projects/merchandising
```

Needs `core`, `sales`, `inventory` and `scm` first (gold only: `fct_sales_product_day`, `fct_inventory_stock_day`, `fct_scm_inbound_day`, `dim_*`).

## Sources (Neon `merch` into bronze `merchandising_*`)

| Table | Load |
|---|---|
| `price_history`, `promotion_items`, `competitor_prices` | append by `created_at` |
| `promotions`, `assortment`, `supplier_claims`, `rafaksi_terms`, `product_terms`, `otb_plan`, `supplier_terms`, `supplier_income` | update by `updated_at` |

Silver: the same eleven (merge on keys; rejects to `ops.quarantine`). Tables are prefixed `merchandising_` / `fct_merchandising_`.

## Gold tables

| Table | Grain |
|---|---|
| `fct_merchandising_sales_day` | store, product, day: STORE sales plus list price, markdown, promo funding, closing stock, `*_py` |
| `fct_merchandising_promo_product_day` | promotion day per store and product: units vs baseline, incremental margin, promo cost |
| `fct_merchandising_price_change` | one row per shelf price change (elasticity, markdown window) |
| `fct_merchandising_assortment_month` | store, product, month: listed, sold, stock |
| `fct_merchandising_product_month` | product, month (chain-wide): sales, margin, sell-through ledger, ABC class, own brand, purchase type |
| `fct_merchandising_category_month` | category, month: open-to-buy budget, committed and received purchases, halo |
| `fct_merchandising_competitor_week` | Monday, product, competitor: price ratio, weight, KVI flag |
| `fct_merchandising_vendor_month` | supplier, month: sales, delivery, rafaksi, supplier income, back margin |
| `fct_merchandising_rafaksi_item`, `fct_merchandising_rafaksi_month` | rafaksi per month, supplier, claim type: entitlement, claimed, approved, rejected, settled, unclaimed, outstanding |
| `fct_merchandising_supplier_claim` | one row per claim: status, dates, days to settle, ageing; `settled_month` + `settled_amount` = rafaksi received (finance P&L) |

## Metric views (`semantic`)

`merchandising_metrics`, `_promo_metrics`, `_range_metrics`, `_price_metrics`, `_rafaksi_metrics`,
`_rafaksi_item_metrics`, `_claim_metrics`, `_product_metrics`, `_category_metrics`, `_competitor_metrics`,
`_vendor_metrics` (prefix `merchandising`). Formulas:
[KPI definitions](../../docs/kpi-definitions.md#merchandising-kpis-metric-views-merchandising_).

## Dashboard *Merchandising & Pricing*

| Page | Shows |
|---|---|
| Promotions | promo sales and share, uplift by month, product and mechanism, scorecards |
| Pricing & range | markdowns, margin, GMROI, listed SKUs, list price changes |
| Rafaksi | entitlement to cash, unclaimed by supplier, recovery, leakage, open claims by age |
| Assortment & ABC | sell-through, own-brand and consignment share, ABC class, new-product index |
| Price & competition | KVI and weighted price index, elasticity, markdown effectiveness |
| Promo ROI | ROI, incremental margin, promo cost, halo, weakest promotions |
| Vendors & back margin | back margin, supplier income, fill rate, on time, vendor scorecard |
| Open-to-buy | budget, committed, remaining, used, received by category |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month, region, store, category, supplier, month status. Price changes, rafaksi and the chain-level
facts (product, category, competitor, vendor) are chain-wide: region and store do not filter them.

## How it runs

Job `merchandising_daily`, run by `retail_daily` after `scm`: `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` + `publish_metric_views` → `quality_checks`.

**Checks that stop the job:** every fact has rows; gross sales, net sales and COGS = the STORE rows of `fct_sales_product_day`; promo net sales = the promoted part; one price-change row per price history row; rafaksi amounts and claim counts = the silver claims; the promotion entitlement = `promo_funding` of the promotion fact; product-month = sales-day fact; vendor sales and delivery = their sources; back margin = silver supplier income + settled rafaksi; open-to-buy budget = the silver plan; one competitor row per price check.

## Design notes

* **Sales definitions** are the sales project's (after returns). Promo share divides by sales before returns.
* **Rafaksi.** Entitlement: PROMO = the promotion's supplier funding; MARKDOWN = (list price - markdown price) x units sold net of returns x the supplier's `support_pct`, 0 for consignment products. Claims are made monthly for the month before and move SUBMITTED, APPROVED or REJECTED, SETTLED. Leakage = entitlement - claimed, counted from the 10th of the next month. Finance reads rafaksi received from `fct_merchandising_supplier_claim`.
* **Baseline** of promo uplift: average units per day in the store over the 28 days before the promotion (days under another promotion left out). `forecast_baseline_units` is a reserved slot; the weekly forecast is per category, too coarse for a product baseline.
* **Limits.** The source keeps only the current range row per store and product. Markdown amounts use the list price in force times units sold (a day-level approximation). Promotions are attributed from the calendar (deepest discount when they overlap). Elasticity is indicative. Competitor prices are fictional checks at three competitors.

## Access (PROD)

`region` limits rows. Markdown amount and %, supplier funding, COGS, margin, GMROI, stock value, promo incremental margin and cost, supplier income, back margin, open-to-buy amounts and **every rafaksi amount** (and `*_py`) are **confidential**. Promo sales, share, uplift, claim counts, approval rate and days to settle stay visible. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
