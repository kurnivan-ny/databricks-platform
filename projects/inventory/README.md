# inventory project

**Do we have the right stock?** Stock on hand, days of cover, stockouts, shrink, scrap, near-expiry stock and
availability per store, product and DC, from the Neon `inventory` schema. Dashboard: **Inventory**.

![Business projects](../../docs/diagrams/business-projects.svg)

## Quick start

```bash
bash scripts/bundle.sh inventory dev deploy
bash scripts/bundle.sh inventory dev run      # inventory_daily
bash scripts/bundle.sh inventory dev verify
.venv/Scripts/python -m pytest projects/inventory
```

Needs `core` and `sales` first (`dim_store`, `dim_product`, `fct_sales_product_day`).

## Sources (Neon `inventory` into bronze `inventory_*`)

| Table | Load |
|---|---|
| `stock_movements`, `stock_counts`, `lost_sales`, `expiry_checks` | append by `created_at` |
| `stock_on_hand` | update by `updated_at` |
| `product_terms` (Neon `merch` schema, per-table `schema` override) | update by `updated_at`: purchase type. Merchandising runs later, so inventory ingests it itself |

## Gold tables

| Table | Grain |
|---|---|
| `fct_inventory_stock_day` | store, product, day: closing stock, with `*_py`; stores only |
| `fct_inventory_dc_stock_day` | DC, product, day: closing stock and DC scrap (no region); read by scm |
| `fct_inventory_loss_day` | store, product, day: shrink, damage, scrap, count adjustments, cycle counts, lost sales, in-stock flag |
| `fct_inventory_health_day` | store, product, day: aged stock (60 / 90 / 180 days), overstock, core-SKU flag, negative stock, sales at cost |
| `fct_inventory_expiry_week`, `fct_inventory_dc_expiry_week` | location, perishable product, Monday check: units expiring in 7 / 30 days, stock, scrap of the next 7 days |

## Metric views (`semantic`)

`inventory_metrics`, `inventory_loss_metrics` (also by `purchase_type`), `inventory_health_metrics`,
`inventory_expiry_metrics`, `inventory_dc_expiry_metrics`, `inventory_dc_scrap_metrics`. Formulas:
[KPI definitions](../../docs/kpi-definitions.md#loss-prevention-and-availability-kpis-inventory-project-phase-8).
Stock is a level: it is averaged over days, never summed. Thresholds (shrink 1.5 %, count accuracy 97 %, aged and overstock limits) are placeholders.

## Dashboard *Inventory*

| Page | Shows |
|---|---|
| Stock | stock, days of cover, stockout trends, heatmap, movers, store scorecard |
| Products & replenishment | received vs sold, sales pace vs cover, stockouts by product, product scorecard |
| Loss prevention & availability | shrink % of sales, count accuracy, lost sales, on-shelf availability |
| Scrap | scrap value, units, % of sales, rate; by category, store, product, DC; loss by purchase type |
| Stock health | aged stock, overstock, core-SKU availability, stock-to-sales, outright vs consignment |
| Near expiry | units expiring in 7 and 30 days, value, DC units, scrapped vs at risk |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month, region, store, category, month status. *Stock on hand* and *Stock value* always show the latest day.

## How it runs

Job `inventory_daily`, run by `retail_daily` after `sales`: `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` + `publish_metric_views` → `quality_checks`.

**Checks:** gold closing stock = stock on hand in the source; shrink, damage, scrap (stores and DCs), count adjustments, counted lines and lost units = silver; units counted above or below the system = the `COUNT_ADJ` movements; stock health ties to the stock-day fact and the silver movements; expiry facts tie to the silver checks.

## Design notes

* The source keys stock by `location_id` (store or DC). Silver keeps both; store facts and KPIs read **stores only**.
* **Lost sales** of online orders shipped from a DC book to `S900` and are not store stockouts, so `fct_inventory_loss_day` leaves them out. Flow: [loss prevention and online flow](../../docs/diagrams/loss-and-online-flow.svg).
* **Scrap** = expired goods thrown away (perishable products, `dim_product.shelf_life_days` set); it lowers closing stock.
* **Aged stock** = no sale for over 60 / 90 / 180 days; **overstock** = days of cover above 60 (needs 28 days of history); **core SKU** = best sellers making 80 % of a category's units in 90 days. The near-expiry comparison is indicative: the ledger has no batches.
* **Purchase type** (outright or consignment) splits stock value, shrink and scrap; consignment stock belongs to the supplier.

## Access (PROD)

`region` limits rows to your regions (DC facts are network level). `stock_value*`, `sales_cost`, `shrink_cost`, `damage_cost`, `scrap_cost`, `count_adj_cost` and their `*_py` are **confidential**. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
