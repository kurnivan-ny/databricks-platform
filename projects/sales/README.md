# sales project

Retail sales and store-performance analytics on a simulated point-of-sale database (Neon
PostgreSQL), ingested over JDBC.

* **Bundle:** `sales`, with targets `dev` (catalog `dev`, folder
  `/Workspace/databricks-platform/dev/sales`) and `prod` (catalog `prod`, folder
  `/Workspace/databricks-platform/prod/sales`).
* **Job `sales_daily`** (`[dev] sales_daily` in dev): serverless, daily at 06:00 UTC, paused in dev. It runs
  these tasks in order:
  1. `ingest_neon`: JDBC copy of the Neon `pos` tables into bronze
  2. `build_silver`
  3. `build_gold`
  4. `publish_metric_views`
  5. `quality_checks`
* **Dashboard `Sales & Store Performance`** (`[dev] …` in dev): pages *Sales*, *Store
  performance* and *About*, built on the metric views. Each KPI card shows CY, LY and change %
  (green/red by direction, inverted for return and discount rate). One global filter panel
  (month, region, store, store type) applies to every page; the month filter defaults to the
  last 3 complete months. See [how the dashboard is built](../../docs/how-it-works.md#how-the-dashboard-is-built).

**Source system.** A simulated point-of-sale database in Neon (`src/sales/oltp/`, workflow
`oltp-simulator.yml`): schema `pos` with stores, products (soft delete), store traffic,
transactions and lines. Neon branch `dev` feeds the `dev` catalog, `main` feeds `prod`; the
job reads them with the read-only login in secret scope `neon-dev` / `neon-prod`. See
[the runbook](../../docs/runbook.md#neon-oltp-source-sales).

**Ingestion** (`src/ingestion/sources.yml`, run by `platform_common.ingestion`): one entry per
source table with its load type. Every bronze row carries `_ingested_at`, `_run_id` and
`_source`. Runs, watermarks and schema changes are logged in `<catalog>.ops`
(`ingestion_runs`, `ingestion_watermarks`, `schema_changes`). See
[the runbook](../../docs/runbook.md#jdbc-ingestion-sales) for full refreshes and failures.

| Layer | Tables | Write mode |
|---|---|---|
| bronze | `sales_pos_transactions`, `sales_pos_transaction_lines` | **append**: new rows by `created_at`, insert-only on keys |
| bronze | `sales_pos_products`, `sales_pos_store_traffic` | **update**: changed rows by `updated_at`, merged on keys |
| bronze | `sales_pos_stores` | **overwrite**: full snapshot |
| silver | `sales_stores`, `sales_products`, `sales_transaction_lines`, `sales_store_traffic` | merge on keys (+ `*_quarantine`) |
| gold | `sales_store_daily`, `sales_store_monthly`, `sales_category_monthly` | replace |
| gold | metric views `sales_store_metrics`, `sales_category_metrics` | `CREATE OR REPLACE VIEW … WITH METRICS` |

KPI formulas: [../../docs/kpi-definitions.md](../../docs/kpi-definitions.md).

Run the tests with `pytest projects/sales` from the repo root.
