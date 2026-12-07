# platform_ops project

The **Platform Ops** dashboard (`[dev] Platform Ops` in dev) over the shared `ops` schema of
each catalog. It has no job: the ops tables are written by every project's ingestion task
(`platform_common.ingestion`) and data-quality task (`platform_common.dq`). The dashboard
only reads them; no extra tables or jobs.

## Pages

Each page has its own filter row (page-level filters, no global filter page). Widgets that
show the latest state or full history ignore the day filter and say so in their subtitle.

* **Ingestion**: filters day (default last 14 days), project, source table.
  * KPI cards: table loads, success rate, failed loads, rows loaded, average load time,
    tables needing attention.
  * Current status per table: keys, watermark column, fails in a row, rows, loaded up to,
    data lag, last success, due by (expected vs actual) and freshness.
  * *Freshness:* hours since each table's last success; watermark progression (data lag at
    each load).
  * *Volume:* incremental rows per day; volume check of the latest load (spike, drop, no new
    rows).
  * *Performance and reliability:* run duration; load time per table; per-table
    reliability (success rate, fails in a row, avg / median / latest / max time, slow-load
    flag, loads with no new rows).
  * *Run history and failures:* ingestion runs (with attempt number) and failed loads.
  * *Schema evolution:* columns added, removed or retyped and the action taken.
* **Data quality**: filters day, project, layer, dimension.
  * KPI cards: rules, rules passing, failing, warning, rows breaking error rules, tables
    checked.
  * *Quality by dimension:* completeness, uniqueness, validity, accuracy, consistency,
    integrity (from DQX rules) and timeliness (from ingestion freshness).
  * *Rule results:* latest result per rule with its description, DQX definition and dimension.
  * *Trends:* rules passing per day by layer; failing rows per day; failing rules; tables
    with the most issues.
  * *Investigation:* rule failure history (most frequent first), checks that could not run
    (ERROR, kept apart from data failures), sample failing rows.
* **About**: data status, how to read it, load types, ops tables, DQX, lineage, owner,
  metric definitions and the dimension mapping.

## Metric definitions

Measured = written by the jobs. Derived = computed by the dashboard SQL.

| Metric | Type | Definition |
|---|---|---|
| Table load | measured | one source table copied once in one ingestion run (`ingestion_runs` row) |
| Success rate | derived | successful table loads / table loads in the filter (every run loads every table, so there are no skipped loads) |
| Rows loaded | derived | rows inserted + updated in bronze |
| Avg load time | derived | average `duration_seconds` per table load, including Neon wake-up |
| Fresh / Stale / Failed | derived | latest load failed = Failed; last success within 26 h = Fresh; else Stale |
| Due by | derived | last success + 26 h: when the table turns stale (job runs daily 06:00 UTC) |
| Fails in a row | derived | failed loads since the table's last success |
| Attempt | derived | run number within one Databricks job run (> 1 = the task was retried) |
| Data lag | derived | hours from now (or a load) to the newest source change loaded (watermark); grows when the source has no changes, so it is informational |
| Incremental volume | derived | rows loaded by successful incremental loads; initial backfills (`watermark_from` NULL) and overwrite snapshots excluded |
| Volume check | derived | latest incremental load vs the average of the last 7 loads that brought rows: spike > 3×, drop < 1/3, no new rows = 0, needs 3 earlier loads |
| Duration check | derived | slow = latest load > 2× the median of earlier loads and at least 10 s longer |
| Rule status | measured | PASS no failing rows, WARN warn rule failing, FAIL error rule failing, ERROR check could not run |
| Rules passing | derived | rules with status PASS / rules (latest result per rule) |
| Times failed | derived | checks of a rule with status FAIL or WARN (ERROR counted separately) |

Times are UTC everywhere.

## Limitations

* **Thresholds are fixed in the dashboard SQL**: 26 h freshness, 3× / ⅓ volume, 2× + 10 s
  duration. Change them in the dataset SQL of `dashboards/platform_ops.lvdash.json` and the
  About text together.
* **The schedule is not read from the job.** "Due by" assumes the daily 06:00 UTC run. Dev's
  schedule is paused, so dev tables go stale unless someone runs the job.
* **Retries**: a retried job task shows as attempt 2 in *Ingestion runs*. Tasks have no retries
  configured today.
* **Volume baselines need history**: the volume check says "Not enough history" until a table
  has 3 earlier incremental loads that brought rows.
* **Old `dq_results` rows** (before dimensions) have no dimension; the dashboard shows the
  rule's current dimension instead.

CI deploys this project after the others (`scripts/changed_projects.py`), so the dashboard is
verified after the project jobs have written the ops tables.

Edit the dashboard in dev, then capture it with
`bash scripts/bundle.sh platform_ops dev capture-dashboard platform_ops`.
