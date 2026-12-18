# platform_ops project

**Are jobs, loads and data rules healthy, and what do usage, cost and access look like?** Two admin
dashboards over the shared `ops` schema and system tables, three SQL alerts and a weekly retention job.
Admins only: viewers have no access to `ops`. Both dashboards use the business theme and have a filter row on
each page (no Filters page).

## Quick start

```bash
bash scripts/bundle.sh platform_ops dev deploy      # dashboards, alerts, retention job (no data job)
bash scripts/bundle.sh platform_ops dev verify
.venv/Scripts/python -m pytest projects/platform_ops
```

CI deploys it after the other projects so the ops tables exist. Edit a dashboard in DEV, then
`bash scripts/bundle.sh platform_ops dev capture-dashboard platform_ops` (or `platform_usage`).

## Sources

| Source | Written by |
|---|---|
| `ops.ingestion_*`, `ops.schema_changes` | every project's ingestion task (`platform_common.ingestion`) |
| `ops.dq_results`, `ops.dq_failures` | every project's data-quality task (`platform_common.dq`) |
| `ops.quarantine` | silver builds (one table per catalog) |
| `ops.dashboards` | every deploy (`scripts/register_dashboards.py`) |
| `system.billing.*`, `system.lakeflow.*`, `system.access.*`, `system.query.history`, `system.information_schema.*`, `system.storage.*` | Databricks |
| `governance.user_access` | the governance project |

## Dashboard *Platform Ops* (daily operations)

Widgets showing the latest state or full history ignore the day filter and say so in their subtitle.

| Page | Filters | Shows |
|---|---|---|
| Overview (the morning check) | environment (default prod) | runs succeeded, failed, running (24 h); stale tables; failing error rules; failed loads; a headline (*All clear* or *N issues need attention*); *Needs attention* list; latest run per job |
| Ingestion | day (14 days), project, source table | loads, success rate, rows, load time; status and freshness per table; volume checks; run history and failures; schema changes |
| Jobs & runs | day, environment, project, job | runs, success rate, duration, runs per day by result and environment (to pace DEV against the daily limit); reliability per job; failed runs; slowest tasks (from `system.lakeflow.*`) |
| Data quality | day, project, layer, dimension | rules passing, failing, warning; quality by dimension; rule results; trends; failure history; checks that could not run; sample failing rows |
| About | | data status, how to read, load types, ops tables, DQX, lineage, owner, metric definitions |

## Dashboard *Platform Usage & Governance*

| Page | Filters | Shows |
|---|---|---|
| Usage & cost | day (30), environment, product | what the platform would cost on a paid plan (Free Edition is not billed): cost month to date, projected month end, per day by product, per project and environment, top 10 jobs, SQL warehouse |
| Access & usage | day, dashboard | users with access, with costs, with all regions; every change to `governance.user_access` (who, when, statement); dashboard views per day and user |
| SQL performance | day, source, warehouse, user | queries, failure rate, median and P95 duration, by source (dashboard, Genie, alert, job, SQL editor), top errors, 20 slowest statements |
| Lineage & impact | day, project, reader type | tables read, readers, cross-project links, downstream impact, tables with no read in 30 days (drop candidates) |
| Storage & optimization | day, catalog, object type | objects against the 500 Free Edition limit, objects per schema and type, objects over time, objects not altered in 90 days, predictive optimization |
| Security & audit | day, user, service | permission changes, denied requests, tokens created, logins, secret reads (never a value), admin actions |
| About | | purpose, sources, how each page is computed, owner |

## Alerts

Defined in `resources/alerts.yml`; daily 08:30 UTC (after the `retail_daily` batch), PROD only (DEV is deployed paused). The Retail Overview alerts are in [retail_overview](../retail_overview/README.md#alerts). Each emails the deploying user when its number is above 0, and again
when it is back to OK.

| Alert | Fires when |
|---|---|
| Ingestion: tables failed or stale | a table's latest load failed, or its last success is older than 26 h |
| Data quality: rules failing | a rule FAILs in silver or gold, or any check could not run (ERROR); bronze failures are expected and not alerted |
| Ingestion: unusual volume | an append table's latest load is a spike (> 3× its last 7 loads with rows), or it got no rows at all in 26 h |

A single small or empty load is not alerted: extra runs between simulator ticks load few rows.

## Retention

`platform_ops_retention` (Sundays 03:00 UTC; paused in DEV) deletes old ops rows by
`src/retention.yml`: sample failing rows after 30 days, rule results and ingestion runs after
365 days, schema changes after 730 days. Watermarks, sources and dashboards hold current
state and are kept. Predictive Optimization (enabled on the catalogs) compacts and vacuums
the files, so the job runs no OPTIMIZE or VACUUM. Run it by hand with
`databricks bundle run -t <target> platform_ops_retention` from this folder.

## Metric definitions

Measured = written by the jobs or read from system tables. Derived = computed by the dashboard SQL.

### Platform Ops

| Metric | Type | Definition |
|---|---|---|
| Table load | measured | one source table copied once in one ingestion run (`ingestion_runs` row) |
| Success rate | derived | successful table loads / table loads in the filter (every run loads every table, so there are no skipped loads) |
| Rows loaded | derived | rows inserted + updated in bronze |
| Avg load time | derived | average `duration_seconds` per table load, including Neon wake-up |
| Fresh / Stale / Failed | derived | latest load failed = Failed; last success within 26 h = Fresh; else Stale |
| Due by | derived | last success + 26 h: when the table turns stale (`retail_daily` runs daily from 05:45 UTC) |
| Fails in a row | derived | failed loads since the table's last success |
| Attempt | derived | run number within one Databricks job run (> 1 = the task was retried) |
| Data lag | derived | hours from now (or a load) to the newest source change loaded (watermark); grows when the source has no changes, so it is informational |
| Incremental volume | derived | rows loaded by successful incremental loads; initial backfills (`watermark_from` NULL) and overwrite snapshots excluded |
| Volume check | derived | latest incremental load vs the average of the last 7 loads that brought rows: spike > 3×, drop < 1/3, no new rows = 0, needs 3 earlier loads |
| Duration check | derived | slow = latest load > 2× the median of earlier loads and at least 10 s longer |
| Rule status | measured | PASS no failing rows, WARN warn rule failing, FAIL error rule failing, ERROR check could not run |
| Rules passing | derived | rules with status PASS / rules (latest result per rule) |
| Times failed | derived | checks of a rule with status FAIL or WARN (ERROR counted separately) |
| Needs attention | derived | open issues, one row each: *Job failed* = the job's latest run failed (last 8 days); *Load failed* = a failed ingestion load in the last 24 h; *DQ rule failing* = latest result FAIL or ERROR; *Table stale* = no successful load for 26 h (same rule as Ingestion) |
| Job run | measured | one `run_id` of type JOB_RUN in `system.lakeflow.job_run_timeline`; the hourly rows of a long run are merged (start = earliest start, end = latest end, result = the row that has one) |
| Run duration | derived | run end minus run start; runs without a result are still running and have none. Task duration is computed the same way from `job_task_run_timeline` |
| Job success rate | derived | succeeded / (succeeded + failed); failed = ERROR, FAILED or TIMED_OUT; cancelled and running runs excluded |
| Fails in a row (job) | derived | failed runs since the job's last success |
| Late | derived | a scheduled, unpaused job with no run since its last scheduled time + 2 h; the schedule is read from the cron of `system.lakeflow.jobs` |
| Manual share | derived | run time of runs not started by the CRON trigger (Run now, API, CI) / all run time |

### Platform Usage & Governance

| Metric | Type | Definition |
|---|---|---|
| Dashboard views | measured | `getPublishedDashboard` events in `system.access.audit` for this environment's dashboards |
| List-price cost (USD) | derived | usage quantity × `system.billing.list_prices` default price, matched on SKU, cloud, unit and the price valid at `usage_start_time`; SKUs without a price (`GENIE_FREE_USAGE`) = 0 USD, shown as "free" |
| Shared | derived | usage without a `project` tag: SQL warehouse, storage, Genie, predictive optimization, networking, untagged jobs. Tagged jobs are dev or prod (`environment` tag) |
| Projected month-end cost | derived | month-to-date cost ÷ days elapsed × days in the month |
| Cost attributed to a project | derived | cost of rows with a `project` tag ÷ total cost in the range |
| Access changes | measured | finished INSERT / UPDATE / DELETE / MERGE statements on `<catalog>.governance.user_access` in `system.query.history` |

Times are UTC everywhere.

## Limitations

### Platform Ops

* **Retired sources stay in history but leave current status.** Current status (Overview,
  freshness, table health, volume, timeliness and the freshness and volume alerts) counts a
  source only while its target table exists in `information_schema.tables` (the
  `current_targets` CTE). When a source is retired and its bronze table dropped, its runs
  stay in the history widgets (table loads, runs, failed loads, schema changes, daily volume)
  but it stops showing as stale. `ingestion_sources` rows of retired targets are ignored.
* **Thresholds are fixed in the dashboard SQL**: 26 h freshness, 3× / ⅓ volume, 2× + 10 s
  duration. Change them in the dataset SQL of `dashboards/platform_ops.lvdash.json` and the
  About text together.
* **Ingestion "due by" assumes the daily `retail_daily` run (from 05:45 UTC).** Dev's schedules are paused, so dev
  tables go stale (and show on the Overview) unless someone runs the job, and dev jobs are
  never flagged *Late*. Job *next due* and *Late* on the Overview do read each job's cron.
* **The Overview mixes two scopes.** Job runs and cost follow the environment filter (job
  tag); tables and quality rules come from the `ops` schema of the catalog the dashboard is
  deployed to and ignore it.
* **System tables arrive late**, from a few minutes to hours. A run that just finished may show
  as running; a run with no result for 3 h shows as *Unknown*. The timeline holds hourly rows
  of a long run, so rows are merged per run; one-time submit runs without a job are not shown.
* **No error message.** `system.lakeflow` has termination codes and failed tasks, not the
  error text: open the run from its job page.
* **Retries**: a retried job task shows as attempt 2 in *Ingestion runs*. Tasks have no retries
  configured today.
* **Volume baselines need history**: the volume check says "Not enough history" until a table
  has 3 earlier incremental loads that brought rows.
* **Old `dq_results` rows** (before dimensions) have no dimension; the dashboard shows the
  rule's current dimension instead.

### Platform Usage & Governance

* **Usage counts published views only.** Opening a dashboard in edit mode or through the
  API is not counted. `system.query.history` keeps a limited window, so old access changes
  disappear from the page (Delta history of the table keeps them).
* **List price is not what you would pay.** Contracts, discounts and committed use change the
  real price; the USD figures are a list-price equivalent. Free Edition is not billed at all.
* **`system.billing.cost` is not provisioned** on this workspace (Delta Sharing), so the page
  prices `system.billing.usage` itself with `system.billing.list_prices`.
* **Usage arrives a few hours late**: today is incomplete, and the projection uses days elapsed
  including today. History starts on 22 Nov 2026.
* **Free Edition daily limit.** When the daily compute quota is used up, jobs and warehouses
  stop until the next day. The page helps pace DEV runs; it does not show the quota itself.
