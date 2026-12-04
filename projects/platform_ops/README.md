# platform_ops project

The **Platform Ops** dashboard (`[dev] Platform Ops` in dev) over the shared `ops` schema of
each catalog. It has no job: the ops tables are written by every project's ingestion task
(`platform_common.ingestion`).

* **Ingestion** page:
  * KPI cards: table loads, success rate, failed loads, rows loaded, average load time and
    tables needing attention.
  * Current status per table, with freshness (Fresh / Stale / Failed).
  * Incremental rows loaded per day, and hours since each table's last successful load.
  * Run duration and the list of ingestion runs.
  * Failed loads with their error, and detected schema changes.
* **About** page: data status, how to read the dashboard, load types, ops tables, lineage and
  owner.
* **Filters:** day (default the last 14 days), project and source table, on every page.

A *Data quality* page will be added with DQX.

Edit the dashboard in dev, then capture it with
`bash scripts/bundle.sh platform_ops dev capture-dashboard platform_ops`.
