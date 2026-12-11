# merchandising project

**Do our promotions, prices and range earn their keep?** Promotion sales, share and uplift,
markdowns, price changes, range breadth and GMROI per store, product and month, from the
prices, promotions and range in the Neon back office plus the till and stock data.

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

**Job `merchandising_daily`**: 06:50 UTC (after `sales_daily` 06:00 and `inventory_daily` 06:30;
paused in DEV). Failures email the deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

Tables are prefixed with the project name: `merchandising_` / `fct_merchandising_`.

| Layer | Table | How it is written |
|---|---|---|
| bronze | `merchandising_price_history` | append by `created_at` (product, valid_from) |
| bronze | `merchandising_promotion_items` | append by `created_at` (item_id) |
| bronze | `merchandising_promotions`, `merchandising_assortment` | update by `updated_at` |
| silver | the same four | merge on keys, rejected rows to `_quarantine` |
| gold | `fct_merchandising_sales_day` | replace: the STORE sales of `fct_sales_product_day` per store, product and day plus list price, markdown, promo funding and closing stock, with last year (`*_py`) |
| gold | `fct_merchandising_promo_product_day` | replace: promotion days per store and product, units vs baseline |
| gold | `fct_merchandising_price_change` | replace: one row per shelf price change |
| gold | `fct_merchandising_assortment_month` | replace: listed, sold and stock per store, product and month, with last year |
| semantic | `merchandising_metrics`, `_promo_metrics`, `_range_metrics`, `_price_metrics` | all KPI formulas |

**Checks that stop the job:** every fact has rows; gross sales, net sales and cogs = the STORE
rows of `fct_sales_product_day`; promo net sales (sales-day and promotion facts) = the promoted
part of `fct_sales_product_day`; one price-change row per price history row.

**Sales definitions.** Net sales, COGS and gross margin are the sales project's (after returns).
Promo share divides by sales before returns (gross − discounts, measure `sales_before_returns`).

**Baseline.** Promo uplift compares promotion days with the product's average units per day
in that store over the 28 days before the promotion (days under another promotion left out).
`forecast_baseline_units` in `fct_merchandising_promo_product_day` is the slot for the weekly forecast
of phase 9; the metric view already prefers it.

**Limits.** The source keeps only the current range row per store and product, so month-end
listing is rebuilt from it (only the latest list or delist is visible). Markdown amounts use
the list price in force times units sold (the sales gold has no line prices), so they are a day-level
approximation. Promotions are attributed from the calendar (deepest discount when they overlap),
not from the till. Promo ROI and sell-through are not built yet.

## Dashboard *Merchandising & Pricing*

Same layout as *Sales & Store Performance* (global Filters page); see the
[dashboard guide](../../docs/dashboards.md).

| Page | Shows |
|---|---|
| Promotions | 6 KPI cards vs last year, promo sales and share trends, uplift by month, uplift heatmap, movers, uplift by product and mechanism, store and product scorecards |
| Pricing & range | 6 KPI cards (markdowns, margin, GMROI, listed SKUs), markdown and range trends, list price changes, markdowns by category, GMROI heatmap, store range scorecard |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month (last 3 complete months), region, store, category, month status (*Closed
month*). List price changes are chain-wide: region and store do not filter them.

## KPIs

Formulas: [KPI definitions](../../docs/kpi-definitions.md#merchandising-kpis-metric-views-merchandising_).
Every KPI except promo uplift and price changes also has last year (`*_py`) and a change.

## Access (PROD)

`region` limits rows to your regions. Markdown amount and %, supplier funding, COGS, margin,
GMROI and stock value (also their `_py` columns) are **confidential**: empty without cost
access. Promo sales, share and uplift stay visible.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
