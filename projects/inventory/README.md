# inventory project

**Do we have the right stock?** Stock on hand, days of cover, stockouts and turnover per
store, product and category, from the stock movements in the Neon back office.

![Business projects](../../docs/diagrams/business-projects.svg)

## Quick start

```bash
bash scripts/bundle.sh inventory dev deploy   # job, metric view, dashboard
bash scripts/bundle.sh inventory dev run      # run inventory_daily once
bash scripts/bundle.sh inventory dev verify   # every dashboard query + governance
.venv/Scripts/python -m pytest projects/inventory
```

Needs the `core` job first: inventory reads stores and products (with unit cost) from
`gold.dim_store` / `gold.dim_product`.

## What runs

**Job `inventory_daily`**: 06:30 UTC (after `core` and `sales_daily`; paused in DEV). Failures email the
deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Layer | Table | How it is written |
|---|---|---|
| bronze | `inventory_stock_movements` | append by `created_at`, insert-only on `movement_id` |
| bronze | `inventory_stock_on_hand` | update by `updated_at` (location, product; `on_order` quantity) |
| silver | same two tables | merge on keys |
| gold | `fct_inventory_dc_stock_day` | replace: closing stock per DC, product and day, with last year (`*_py`); read by the SCM metric view `scm_dc_stock_metrics` |
| gold | `fct_inventory_stock_day` | replace: closing stock per store, product and day (keys, measures, `region`), with last year (`*_py`); store and product attributes come from core's `dim_store` / `dim_product` via metric-view joins |
| semantic | metric view `inventory_metrics` | all KPI formulas |

**Locations (phase 3).** The source keys stock by `location_id` (store or DC) and has nine movement types (`DC_RECEIPT`, `DC_ISSUE`, `SHRINK`, `DAMAGE`, `COUNT_ADJ` are new). Silver keeps every location with `location_type`; `fct_inventory_stock_day` and every KPI read **stores only**, so their meaning is unchanged (shrink, damage and count adjustments lower closing stock). Phase 4 adds `fct_inventory_dc_stock_day` (closing stock per DC, product and day, no region) for the SCM dashboard's DC stock page; `stock_counts` and `lost_sales` are not ingested yet.

**Check that stops the job:** gold closing stock = stock on hand in the source.

## Dashboard *Inventory*

Same layout as *Sales & Store Performance*; see the [dashboard guide](../../docs/dashboards.md).

| Page | Shows |
|---|---|
| Stock | 6 KPI cards vs last year, average stock and stockout trends, units sold by region, days-of-cover heatmap, store and category movers, category charts, store scorecard |
| Products & replenishment | 6 KPI cards, units received vs sold, units sold vs LY, sales pace vs cover, stockouts by product, store charts, product scorecard |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month (last 3 complete months), region, store, category, month status (*Closed
month*). *Stock on hand* and *Stock value* always show the latest day.

## KPIs

Stock is a level, not a flow: it is averaged over days, never summed.

| KPI | Formula |
|---|---|
| Stock on hand | closing stock on the latest day |
| Stock value | stock on hand × unit cost (**confidential**) |
| Average stock | daily closing stock, averaged |
| Days of cover | average stock ÷ average units sold per day |
| Stockout rate | store-product-days with stock ≤ 0 ÷ all store-product-days |
| Inventory turnover | units sold ÷ average stock |

Every KPI also has a last-year version (`*_py`) and a change (`*_yoy`).

## Access (PROD)

`region` limits rows to your regions. `stock_value` (and `stock_value_py`) is
**confidential**: empty without cost access.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
