# sales project

Retail sales and store-performance analytics on synthetic POS and door-counter data.

* **Bundle:** `sales`, with targets `dev` (catalog `dev`, folder
  `/Workspace/databricks-platform/dev/sales`) and `prod` (catalog `prod`, folder
  `/Workspace/databricks-platform/prod/sales`).
* **Job `sales_daily`** (`[dev] sales_daily` in dev): serverless, daily at 06:00 UTC, paused in dev. It runs
  these tasks in order:
  1. `generate_data`
  2. `build_bronze`
  3. `build_silver`
  4. `build_gold`
  5. `publish_metric_views`
  6. `quality_checks`
* **Dashboard `Sales & Store Performance`** (`[dev] …` in dev): pages *Sales*, *Store
  performance* and *About*, built on the metric views. Each KPI card shows CY, LY and change %
  (green/red by direction, inverted for return and discount rate). One global filter panel
  (month, region, store, store type) applies to every page; the month filter defaults to the
  last 3 complete months. See [how the dashboard is built](../../docs/how-it-works.md#how-the-dashboard-is-built).

**Source system (in progress).** A simulated point-of-sale database in Neon
(`src/sales/oltp/`, workflow `oltp-simulator.yml`) is replacing the synthetic landing files:
schema `pos` with stores, products (soft delete), store traffic, transactions and lines. Until
JDBC ingestion lands, the job still reads the landing files. See
[the runbook](../../docs/runbook.md#neon-oltp-source-sales).

| Layer | Tables | Write mode |
|---|---|---|
| bronze | `sales_transactions_raw`, `sales_store_traffic_raw` | append new landing files |
| bronze | `sales_stores_raw`, `sales_products_raw` | replace (master-data snapshots) |
| silver | `sales_stores`, `sales_products`, `sales_transaction_lines`, `sales_store_traffic` | merge on keys (+ `*_quarantine`) |
| gold | `sales_store_daily`, `sales_store_monthly`, `sales_category_monthly` | replace |
| gold | metric views `sales_store_metrics`, `sales_category_metrics` | `CREATE OR REPLACE VIEW … WITH METRICS` |

KPI formulas: [../../docs/kpi-definitions.md](../../docs/kpi-definitions.md).

Run the tests with `pytest projects/sales` from the repo root.
