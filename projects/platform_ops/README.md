# platform_ops project

Two admin dashboards over the shared `ops` schema of each catalog, **SQL alerts** and a
weekly **retention** job:

* **Platform Ops** (`[dev] Platform Ops` in dev): daily operations: the morning overview, ingestion,
  job runs and data quality.
* **Platform Usage & Governance** (`[dev] Platform Usage & Governance` in dev): what the
  platform would cost, who may see what, who uses which dashboard, SQL performance, lineage and
  impact, Unity Catalog storage and the audit log.

The ops tables are written by every project's ingestion task (`platform_common.ingestion`) and
data-quality task (`platform_common.dq`); `ops.dashboards` is refreshed by every deploy
(`scripts/register_dashboards.py`, one row per dashboard resource). Both dashboards are admins
only: the `ops` schema is not granted to viewers, and the bundle sets no extra dashboard
permissions. Both use the same theme as the business dashboards.

## Pages

### Platform Ops

Each page has its own filter row (page-level filters, no global filter page). Widgets that
show the latest state or full history ignore the day filter and say so in their subtitle.

* **Overview** (first page, the morning check): filter environment (default prod).
  * Status cards: runs succeeded / failed / still running (started in the last 24 h), tables
    past the 26 h freshness rule, error-level DQ rules failing, tables with a failed load in 24 h,
    list-price cost month to date (USD) and a one-line headline (*All clear* or *N issues need
    attention*).
  * *Needs attention*: one row per issue (job failed, load failed, DQ rule failing, table
    stale) with object, project, since and detail, worst first, then oldest first.
  * *Latest run per job*: last start, duration, result, timing (on time, late, paused) and next
    due. Red = failed, amber = late or running, green = succeeded.
  * A short guide: what to check each morning and which page to open next.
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
* **Jobs & runs**: filters day (default last 14 days), environment, project, job. Data comes
  from `system.lakeflow.*`.
  * KPI cards: runs, success rate, failed runs, average duration, longest run, manual share of
    run time.
  * *Runs per day*: by result (stacked) and by environment (to pace DEV against the Free
    Edition daily limit).
  * *Duration and reliability*: duration per job (8 longest jobs), failure rate per job (worst
    first).
  * *Details*: reliability per job (runs, success %, avg / median / P95 / max duration, last
    result, last success, fails in a row), failed runs (job, failed task, termination code) and
    the 15 slowest tasks. Reliability's last result, last success and fails in a row ignore the
    day filter.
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

### Platform Usage & Governance

Same filter rules: one filter row per page. Admins only.

* **Usage & cost**: filters day (default last 30 days), environment (dev / prod / shared),
  product. Shows what the platform would cost on a paid plan: Free Edition is not billed.
  * KPI cards: cost month to date, cost in the range, DBU in the range, average cost per day,
    projected month-end cost, share of cost attributed to a project.
  * *Where the cost comes from:* cost per day by product; cost per project split dev / prod.
  * *Trend and jobs:* cost per month by environment; top 10 jobs by cost.
  * *SQL warehouse:* cost per day by warehouse, and how to read the page.
  * *Detail:* day, product, SKU, project, environment, quantity, unit, unit price and cost.
* **Access & usage**: filters day, dashboard.
  * KPI cards: users with access, users who see costs, users with all regions, dashboard
    views, active viewers and dashboards used (last 30 days).
  * *Access*: the ABAC access table `governance.user_access`, and every INSERT / UPDATE /
    DELETE on it (who, when, statement) from `system.query.history`.
  * *Dashboard usage*: published dashboards opened per day and per user, from
    `system.access.audit` joined to `ops.dashboards` (last 90 days).
  * *Using the dashboards*: a short guide for business users and the data team.
* **SQL performance**: filters day (default last 14 days), source, warehouse, user. From
  `system.query.history`.
  * KPI cards: queries, failure rate, median and P95 duration, active users, result cache hits.
  * *Volume and latency*: queries per day by outcome; P50 and P95 duration per day.
  * *By source, warehouse and user*: source is dashboard, Genie, alert, job, notebook or SQL
    editor (from `query_source`), otherwise the client application.
  * *Failures and slow statements*: top error messages and the 20 slowest statements (text cut
    at 200 characters).
* **Lineage & impact**: filters day (default last 30 days), project, reader type. From
  `system.access.table_lineage` and `column_lineage`.
  * KPI cards: tables read, read events, readers, table-to-table links, cross-project links,
    tables idle for 30 days.
  * *Most-read tables* and reads per day by reader type.
  * *Impact*: downstream tables per table; reads across projects (to check data contracts);
    columns that other projects depend on.
  * *Candidates to drop*: tables with no read in 30 days (frees Unity Catalog quota). The
    project of a table comes from its name (`dim_*` = core); schemas are layers.
* **Storage & optimization**: filters day (default last 30 days, predictive optimization only),
  catalog, object type. From `system.information_schema.tables` and `system.storage`.
  * KPI cards: objects against the 500 Free Edition limit (objects, left, share used; they
    ignore the filters), tables, views, objects not altered in 90 days.
  * Objects over time (running count by creation date), objects per schema and type, latest
    changes, objects not altered for 90 days, predictive optimization operations per day and
    per table.
  * Not available: table size in bytes (not in `information_schema`; `DESCRIBE DETAIL` runs per
    table). Storage cost is on Usage & cost. Dropped objects leave no history in the trend.
* **Security & audit**: filters day (default last 14 days), user, service. From
  `system.access.audit`.
  * KPI cards: permission changes, denied requests, tokens created, logins, secret reads,
    admin actions.
  * Permission changes (grant, revoke), denied requests per day and in detail, token events
    per day and per user, logins per day and per user, secret scope access (never a secret
    value), admin actions.
  * Events are classified by action name, so a new action type may need a rule in the dataset.
* **About**: purpose, sources (`system.billing.*`, `system.lakeflow.jobs`,
  `system.compute.warehouses`, `system.access.*`, `system.query.history`,
  `system.information_schema.tables`, `system.storage.*`, `governance.user_access`,
  `ops.dashboards`), how each page is computed, owner.

## Alerts

Defined in `resources/alerts.yml`; daily 08:30 UTC (after the `retail_daily` batch), PROD only (DEV
is deployed paused). Each emails the deploying user when its number is above 0, and again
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

CI deploys this project after the others (`scripts/changed_projects.py`), so the dashboard is
verified after the project jobs have written the ops tables.

Edit a dashboard in dev, then capture it with
`bash scripts/bundle.sh platform_ops dev capture-dashboard platform_ops` (or
`platform_usage`). The resource key is the file name without `.lvdash.json`.
