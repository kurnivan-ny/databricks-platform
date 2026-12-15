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
`gold.dim_store` / `gold.dim_product`. Since phase 8 it also needs `sales_daily` (reads `gold.fct_sales_product_day`).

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
| bronze / silver | `inventory_stock_counts`, `inventory_lost_sales` | append by `created_at` (bronze), merge (silver) |
| gold | `fct_inventory_loss_day` | replace: shrink, damage, scrap (expired goods), count adjustments, cycle counts, lost sales and an in-stock flag per store, product and day (every day of the stock fact), with last year (`*_py`, same weekday) |
| semantic | metric view `inventory_metrics` | stock KPIs |
| semantic | metric view `inventory_loss_metrics` | loss prevention and availability KPIs |

**Locations (phase 3).** The source keys stock by `location_id` (store or DC) and has nine movement types (`DC_RECEIPT`, `DC_ISSUE`, `SHRINK`, `DAMAGE`, `COUNT_ADJ` are new). Silver keeps every location with `location_type`; `fct_inventory_stock_day` and every KPI read **stores only**, so their meaning is unchanged (shrink, damage and count adjustments lower closing stock). Phase 4 adds `fct_inventory_dc_stock_day` (closing stock per DC, product and day, no region) for the SCM dashboard's DC stock page; `stock_counts` and `lost_sales` are ingested since phase 8 (below).

**Loss prevention (phase 8).** `fct_inventory_loss_day` reads silver movements (`SHRINK`, `DAMAGE`, `COUNT_ADJ`), cycle counts and lost sales, plus sales' `fct_sales_product_day` for the demand and net-sales denominators, so the job runs after `sales_daily`. Cost columns (`*_cost`) are **confidential** (ABAC mask), `region` is the row scope. Lost units of online orders shipped from a DC are booked to the online store `S900` in the source and are not store stockouts, so they are not in the fact. Targets (shrink 1.5 % of sales, count accuracy 97 %) are placeholders. Flow: [loss prevention and online flow](../../docs/diagrams/loss-and-online-flow.svg).

**Scrap (phase 12).** `SCRAP` movements are expired goods thrown away (perishable products only: `dim_product.shelf_life_days` is set). Store scrap is in `fct_inventory_loss_day` (`scrap_units`, `scrap_cost` confidential, `scrap_retail`, plus `received_units` and `is_perishable` for the scrap rate); DC scrap is in `fct_inventory_dc_stock_day` (`scrap_units`, `scrap_cost`) and the SCM metric view. Scrap also lowers closing stock. Near-expiry stock (`expiry_checks`) is not ingested yet.

**Checks that stop the job:** gold closing stock = stock on hand in the source; gold shrink, damage, scrap (stores and DCs), count adjustments, counted lines and lost units = silver (`loss_checks` in `entrypoint.py`); units counted above or below the system = the `COUNT_ADJ` movements booked.

## Dashboard *Inventory*

Same layout as *Sales & Store Performance*; see the [dashboard guide](../../docs/dashboards.md).

| Page | Shows |
|---|---|
| Stock | 6 KPI cards vs last year, average stock and stockout trends, units sold by region, days-of-cover heatmap, store and category movers, category charts, store scorecard |
| Products & replenishment | 6 KPI cards, units received vs sold, units sold vs LY, sales pace vs cover, stockouts by product, store charts, product scorecard |
| Scrap | 6 KPI cards (scrap value, cost, units, % of sales, rate, total loss), trends, scrap by category, store and product |
| Loss prevention & availability | 6 KPI cards (shrink % of sales, shrink and damage at cost, count accuracy, lost sales, lost sales % of demand, on-shelf availability), four trends vs last year, shrink by store × category and category, lost sales by product and store, store scorecard |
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

Loss prevention and availability (metric view `inventory_loss_metrics`; last year = same weekday, 364 days earlier):

| KPI | Formula |
|---|---|
| Shrink % of sales | (shrink + damage units × list price) ÷ net sales of the store channel (target 1.5 %, placeholder) |
| Shrink and damage | the same units × unit cost (**confidential**) |
| Scrap % of sales | scrap units × list price ÷ net sales of the store channel; scrap value and units on the Scrap page |
| Scrap rate | scrap units ÷ units received (supplier deliveries) of perishable products |
| Total loss | shrink + damage + scrap, at retail or cost (**confidential**) |
| Count accuracy | counted lines where counted = system ÷ lines counted (target 97 %, placeholder) |
| Lost sales / % of demand | lost units × shelf price; lost units ÷ (sold + lost units) |
| On-shelf availability | store-product-days in stock ÷ store-product-days |

## Access (PROD)

`region` limits rows to your regions. `stock_value`, `shrink_cost`, `damage_cost`, `scrap_cost` and `count_adj_cost` (and their `*_py`) are
**confidential**: empty without cost access.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
