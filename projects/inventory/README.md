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

**Job `inventory_daily`**: run by `retail_daily` after `sales_daily` (own 06:30 schedule paused). Failures email the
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
| bronze / silver | `inventory_expiry_checks`, `inventory_product_terms` | append by `created_at` (weekly near-expiry checks); update by `updated_at` (purchase type, ingested from Neon `merch.product_terms` by a per-table schema override) |
| gold | `fct_inventory_health_day` | replace: aged stock, overstock, core-SKU flag, negative stock and sales at cost per store, product and day (stock-day calendar), with last year (`*_py`) |
| gold | `fct_inventory_expiry_week`, `fct_inventory_dc_expiry_week` | replace: weekly near-expiry check per store (with `region`) or DC, perishable product and Monday, with the scrap of the following 7 days and last year (`*_py`) |
| semantic | metric view `inventory_metrics` | stock KPIs |
| semantic | metric view `inventory_loss_metrics` | loss prevention and availability KPIs (also split by `purchase_type`) |
| semantic | metric views `inventory_health_metrics`, `inventory_expiry_metrics`, `inventory_dc_expiry_metrics`, `inventory_dc_scrap_metrics` | stock health, near expiry (stores, DCs) and DC scrap |

**Locations (phase 3).** The source keys stock by `location_id` (store or DC) and has nine movement types (`DC_RECEIPT`, `DC_ISSUE`, `SHRINK`, `DAMAGE`, `COUNT_ADJ` are new). Silver keeps every location with `location_type`; `fct_inventory_stock_day` and every KPI read **stores only**, so their meaning is unchanged (shrink, damage and count adjustments lower closing stock). Phase 4 adds `fct_inventory_dc_stock_day` (closing stock per DC, product and day, no region) for the SCM dashboard's DC stock page; `stock_counts` and `lost_sales` are ingested since phase 8 (below).

**Loss prevention (phase 8).** `fct_inventory_loss_day` reads silver movements (`SHRINK`, `DAMAGE`, `COUNT_ADJ`), cycle counts and lost sales, plus sales' `fct_sales_product_day` for the demand and net-sales denominators, so the job runs after `sales_daily`. Cost columns (`*_cost`) are **confidential** (ABAC mask), `region` is the row scope. Lost units of online orders shipped from a DC are booked to the online store `S900` in the source and are not store stockouts, so they are not in the fact. Targets (shrink 1.5 % of sales, count accuracy 97 %) are placeholders. Flow: [loss prevention and online flow](../../docs/diagrams/loss-and-online-flow.svg).

**Scrap (phase 12).** `SCRAP` movements are expired goods thrown away (perishable products only: `dim_product.shelf_life_days` is set). Store scrap is in `fct_inventory_loss_day` (`scrap_units`, `scrap_cost` confidential, `scrap_retail`, plus `received_units` and `is_perishable` for the scrap rate); DC scrap is in `fct_inventory_dc_stock_day` (`scrap_units`, `scrap_cost`) and the SCM metric view. Scrap also lowers closing stock. Near-expiry stock is in phase 13.3 (below).

**Stock health and near expiry (phase 13.3).** `fct_inventory_health_day` is built on the stock-day calendar (stores only): *aged stock* = closing stock with no sale for over 60 / 90 / 180 days (a pair that never sold counts from its first movement); *overstock* = days of cover above 60 (stock ÷ units sold per day of the last 28 days, placeholder threshold; needs 28 days of history and some sales); *core SKU* = per store and category the best sellers that make 80 % of the units of the last 90 days (one flag per store and product, today's range for every day); negative stock days; sales at cost for the stock-to-sales ratio (average stock value ÷ monthly sales at cost). The weekly Monday checks `expiry_checks` (stores and DCs) give units expiring within 7 and 30 days; the facts add the stock on the check day and the scrap of the next 7 days (at risk vs scrapped, indicative: the ledger has no batches). **Purchase type** (outright or consignment) comes from `merch.product_terms`, ingested here as `inventory_product_terms`: merchandising runs after inventory (06:50), so inventory never reads its tables. Stock value, shrink and scrap are split by `purchase_type`. Values at cost (`stock_value*`, `sales_cost`) are **confidential**; the expiry facts of stores carry `region`, DC facts are network level.

**Checks that stop the job:** gold closing stock = stock on hand in the source; gold shrink, damage, scrap (stores and DCs), count adjustments, counted lines and lost units = silver (`loss_checks` in `entrypoint.py`); units counted above or below the system = the `COUNT_ADJ` movements booked; stock health ties to the stock-day fact and to the silver movements (aged units recomputed, overstock recomputed), and the expiry facts to the silver checks and the stock on the check days (`health_checks`).

## Dashboard *Inventory*

Same layout as *Sales & Store Performance*; see the [dashboard guide](../../docs/dashboards.md).

| Page | Shows |
|---|---|
| Stock | 6 KPI cards vs last year, average stock and stockout trends, units sold by region, days-of-cover heatmap, store and category movers, category charts, store scorecard |
| Products & replenishment | 6 KPI cards, units received vs sold, units sold vs LY, sales pace vs cover, stockouts by product, store charts, product scorecard |
| Scrap | 6 KPI cards (scrap value, cost, units, % of sales, rate, total loss), trends, scrap by category, store and product, DC scrap trend and by DC, loss and scrap by purchase type |
| Stock health | 6 KPI cards (aged stock, aged value, overstock, core-SKU availability, stock-to-sales, negative stock days), four trends vs last year, stock by days since last sale, outright vs consignment, aged share by category and store, heatmap, product and store scorecards |
| Near expiry | 6 KPI cards (expiring in 7 and 30 days, value, share, DC units, scrapped vs at risk), weekly trends for stores and DCs, at risk vs scrapped, breakdowns by category, store, product and DC, store scorecard |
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

Stock health and near expiry (phase 13.3; `inventory_health_metrics`, `inventory_expiry_metrics`; thresholds are placeholders):

| KPI | Formula |
|---|---|
| Aged stock (units, value, share) | closing stock (at cost) with no sale for over 60 / 90 / 180 days ÷ stock on hand, latest day |
| Overstock (units, value, share) | stock of store-products with days of cover above 60 (28-day sales) ÷ stock on hand, latest day |
| Core-SKU availability | core store-product-days with stock ÷ core store-product-days |
| Negative stock days | store-product-days with closing stock below zero (data quality signal) |
| Stock-to-sales | average stock value ÷ monthly sales at cost (30-day month); 1.0 = one month of sales |
| Near expiry (units, value, share) | units expiring within 7 / 30 days at the latest weekly check (30 includes 7), at cost, ÷ perishable stock on the check day |
| Scrapped vs at risk | scrap in the 7 days from the check ÷ units expiring within 7 days at the check (complete weeks, indicative) |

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

`region` limits rows to your regions. `stock_value*`, `sales_cost`, `shrink_cost`, `damage_cost`, `scrap_cost` and `count_adj_cost` (and their `*_py`) are
**confidential**: empty without cost access.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
