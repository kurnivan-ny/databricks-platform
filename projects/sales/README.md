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
  4. `data_quality`: DQX rules on bronze, silver and gold (report-only), beside
     `publish_metric_views`
  5. `publish_metric_views`
  6. `quality_checks`
* **Dashboard `Sales & Store Performance`** (`[dev] …` in dev): pages *Sales*, *Store
  performance* and *About*, built on the metric views. Each KPI card shows CY, LY and change %
  (green/red by direction, inverted for return and discount rate). One global filter panel
  (month, region, store, store type) applies to every page; the month filter defaults to the
  last 3 complete months. See [how the dashboard is built](../../docs/how-it-works.md#how-the-dashboard-is-built).

**Source system.** A simulated point-of-sale database in Neon (`src/sales/oltp/`, workflow
`oltp-simulator.yml`): schema `pos` with stores, products (soft delete), store traffic,
transactions and lines. Neon has one branch, `main`; both the `dev` and `prod` catalogs read
it with the read-only `lakehouse_ro` login in secret scope `neon-prod`. See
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

**Data quality** (`src/quality/dq_checks.yml`, run by `platform_common.dq` with
[DQX](https://databrickslabs.github.io/dqx/) 0.17.0): rules per table with level `error` or
`warn`. Results per rule land in `<catalog>.ops.dq_results`, sample failing rows in
`ops.dq_failures`, and show on the Platform Ops *Data quality* page. Report-only: the silver
expectations in `tables.yml` still decide which rows are dropped.

KPI formulas: [../../docs/kpi-definitions.md](../../docs/kpi-definitions.md).

Run the tests with `pytest projects/sales` from the repo root.
