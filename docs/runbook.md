# Runbook

Day-to-day operations for the platform. Commands run from the repository root in Git Bash
(Windows) or any POSIX shell.

1. [Local setup](#local-setup)
2. [Deploy, run and verify a project](#deploy-run-and-verify-a-project)
3. [Release to PROD](#release-to-prod)
4. [Roll back a project](#roll-back-a-project)
5. [Change tables, KPIs or the dashboard](#change-tables-kpis-or-the-dashboard)
6. [Add a project](#add-a-project)
7. [Neon OLTP source (sales)](#neon-oltp-source-sales)
8. [JDBC ingestion (sales)](#jdbc-ingestion-sales)
9. [Data quality (DQX)](#data-quality-dqx)
10. [Grant or revoke data access](#grant-or-revoke-data-access)
11. [Rotate tokens and passwords](#rotate-tokens-and-passwords)
12. [Troubleshooting](#troubleshooting)
13. [DEV workspace](#dev-workspace)

## Local setup

First time? Follow the [setup guide](setup.md): laptop, Databricks, Neon, secret scope and
GitHub, step by step. Day to day you only need:

```bash
.venv/Scripts/python -m pytest
```

DEV and PROD are two Databricks workspaces. `scripts/bundle.sh` picks the CLI profile by
target: `dev` uses profile `dev` (`DATABRICKS_DEV_PROFILE` overrides), `prod` uses
`free-edition` (`DATABRICKS_PROD_PROFILE` overrides). An exported `DATABRICKS_CONFIG_PROFILE`
is ignored there; with `DATABRICKS_HOST` set (CI) no profile is used. For a script or CLI
call outside `bundle.sh`, pass `--profile` or export `DATABRICKS_CONFIG_PROFILE` yourself.
`bash scripts/bundle.sh core dev whoami` shows which workspace a target talks to.

## Deploy, run and verify a project

`scripts/bundle.sh <project> <dev|prod> <command>` is the single entry point, both for
people and for CI.

| Command | What it does |
|---|---|
| `validate` | renders dashboard templates, then `databricks bundle validate` |
| `deploy` | renders, then `databricks bundle deploy` (stops on destructive changes) |
| `run` | runs the project job `<project>_daily` and waits for it (skipped for a bundle without one, such as `platform_ops`) |
| `verify` | runs every widget query of the deployed dashboard, then the project's `verify.py` if it has one (governance: policies and tags) |
| `summary` | shows deployed resources and their URLs |
| `capture-dashboard <key>` | pulls UI edits of a DEV dashboard back into its JSON (to explore; business dashboards are generated from their spec) |
| `destroy` | removes the deployment (refused for prod unless `ALLOW_PROD_DESTROY=1`) |

```bash
bash scripts/bundle.sh sales dev deploy
bash scripts/bundle.sh sales dev run
bash scripts/bundle.sh sales dev verify
```

Deployments land in `/Workspace/databricks-platform/<target>/<project>`. DEV is shared:
every pull request deploys its changed projects there when CI passes, so the latest deploy
wins. To put DEV back to `main`, run **Actions → Deploy DEV** with `all`.

**DEV data.** DEV has its own workspace. Its bronze is a frozen `DEEP CLONE` of PROD
bronze, read through the Delta Sharing catalog `prod_share` (the share covers the whole schema
`prod.bronze`, so new PROD bronze tables appear automatically). A run keeps the bronze
tables DEV already has. Tables DEV lacks (first build, new project) are cloned from
`prod_share`; sources PROD does not have yet are ingested from Neon (scope `neon-dev`).
Silver, gold and the metric views are rebuilt on every run, so DEV numbers only change when the
code changes, and CI runs are reproducible and cost no clone or Neon traffic. Refresh
(re-clones every table from PROD, and re-ingests new sources from Neon):

```bash
cd projects/sales
databricks --profile dev bundle run -t dev sales_daily --params refresh_bronze_snapshot=true
```

Why not "always ingest"? It would make DEV numbers move between CI runs and spend Neon
compute on every PR. After a Neon reseed, refresh with `full_refresh=true` as for PROD.

## Release to PROD

1. Open a pull request into `main`; CI passes and DEV is deployed from it. Check DEV.
2. Merge it. **Deploy PROD** starts and waits in the `prod` environment.
3. In GitHub, open **Actions → Deploy PROD → Review deployments** and approve.
4. The workflow deploys, runs the job, verifies the dashboard and tags
   `release/<project>/<timestamp>`.

## Roll back a project

1. List the rollback points:

   ```bash
   git fetch --tags
   git tag -l 'release/sales/*' --sort=-creatordate
   ```
2. In GitHub, open **Actions → Deploy PROD → Run workflow** and set
   `project = sales` and `ref = release/sales/<timestamp>`.
3. Approve the run. It restores the code, job, dashboard and metric views of that release.
4. Revert the faulty change on `main`. Otherwise the next merge that touches the project
   deploys it again.

Data is not rolled back. To restore a table, use Delta time travel, e.g.
`RESTORE TABLE prod.gold.fct_sales_store_month TO VERSION AS OF <n>`.

## Change tables, KPIs or the dashboard

| Change | Steps |
|---|---|
| **Source table** | Add an entry to `src/ingestion/sources.yml` (source, target, `load`, `keys`, `watermark`), then a silver `SELECT` that reads it. |
| **Table** | Add or edit a `SELECT` file under `src/tables/<layer>/`, then add or edit its entry in `src/tables/tables.yml`. Tables build top to bottom. Last-year columns: list them under `prior_year:` instead of writing a self-join (`*_py` is added by the builder). |
| **KPI** | 1. Add or edit the KPI in `catalog/kpis.yml` (one name, one label, quote text that contains commas or colons) and run `python scripts/build_kpi_docs.py generate` (writes `docs/kpi-catalog.md`; a test fails when it is stale). 2. Write its measure **once** in `src/metric_views/*.yaml` with `compare: py \| yoy \| yoy_pts`; `<kpi>_py` and `<kpi>_yoy` (or `_yoy_pts`) are generated (`py_expr` if last year cannot be derived from `expr`). 3. Refresh the pinned measures and review the diff: `UPDATE_SNAPSHOTS=1 .venv/Scripts/python -m pytest shared/tests/test_metric_view_snapshot.py`. 4. Sales only: the matching function in `src/sales/kpis.py` (the quality checks recompute KPIs with it) and `docs/kpi-definitions.md`. |
| **Semantic schema** | `publish-metric-views` creates `<catalog>.semantic` if needed and publishes every `src/metric_views/*.yaml` there (bundle variable `semantic_schema`). Business users and dashboards query this schema; in PROD `account users` may read it (governance job). `${semantic_schema}` works inside metric-view files. |
| **Rename or remove a table or view** | Renaming an entry does not drop the old object. List it under `retire:` in `src/tables/tables.yml` (tables and views, `{schema: gold, name: old_name, type: table}`; bronze tables drop with the silver build) or in `src/metric_views/retire.yml` (`retire:` with `type: view`). The job drops it `IF EXISTS` after the build and logs `retired ...`. Add it only once the replacement is live and reconciled; remove the entry after PROD has run it. |
| **Reconcile old and new metric views** | `python scripts/reconcile_metric_views.py --pair dev.gold.<view>=dev.semantic.<view>` (or `--catalog dev` for every view in both schemas). It compares every shared measure by month, month x region and month x store with a relative tolerance of 1e-6 and exits 1 on any mismatch. Run it before switching a dashboard. |
| **Data freshness and status on a dashboard** | Add `- {data_status: <project>}` to the spec `datasets:`. It reads `<catalog>.semantic.data_status` (rows 1-4: last refresh, refresh status, last ingestion, data quality), which the governance job (re)creates after every deploy and daily. Dashboard-only rows (coverage, schedule) live in a view `src/metric_views/<project>_data_coverage.sql` (published to `semantic`, so viewers need no gold access) and the spec adds them with `extra: SELECT sort_order, item, detail FROM __CATALOG__.__SEMANTIC_SCHEMA__.<project>_data_coverage`. |
| **Deploy order** | CI deploys `core`, then `sales` (others read their tables), then the rest alphabetically, then `governance` and `platform_ops` (`DEPLOY_FIRST` / `DEPLOY_LAST` in `scripts/changed_projects.py`). |
| **Dashboard** | Edit `dashboards/<name>.spec.yml`, run `python scripts/build_dashboards.py generate`, deploy and verify DEV, commit the spec and the JSON ([dashboard guide](dashboards.md#change-a-dashboard)). |

Before pushing, run `.venv/Scripts/python -m pytest`. The tests check that every dashboard
field exists in the metric views and that every table reads only tables built before it;
`shared/tests/test_projects.py` checks the platform rules (targets, job, configs) of every
project at once.

## Add a project

1. Run `bash scripts/new_project.sh <name>` (lower-case, e.g. `finance`). It copies
   `templates/project` to `projects/<name>` with the platform's shape already in place: the
   job `<name>_daily` (ingest → silver → DQ gate → gold → DQ + metric views) from the shared
   factory (`resources/__init__.py` → `platform_common.bundle`), the shared entrypoint
   (`platform_common.job_entrypoint`), frozen DEV bronze, failure email.
2. Fill in every `TODO(new-project)` marker the script lists: source tables, SQL, quality
   rules, metric view, job description and (standalone, paused) cron, README. Add the job to the
   orchestrator (`projects/orchestration`), after the jobs it reads. The shared platform tests
   (`pytest shared/tests/test_projects.py`) cover every project and fail until none is left.
3. New source data needs a migration and read grants for the read-only login (see *Neon OLTP
   source*); another database needs its own secret scope ([secrets.md](secrets.md)). Gold
   columns named `region` or `cogs…` need ABAC `column_tags`.
4. Optional: a dashboard (`dashboards/<name>.spec.yml`, generated into `*.lvdash.json`, +
   `resources/dashboard.yml`) or a Genie space, as in `projects/sales`.
5. Open a pull request. CI detects the new project automatically, deploys it to DEV (tables
   PROD does not have yet are read from the source), and merging deploys it to PROD.

## Daily PROD batch (orchestration)

PROD runs **one** scheduled job, `retail_daily` (05:45 UTC, bundle `projects/orchestration`).
It starts each project's own job as a `run_job_task`, in dependency order, so a project never
starts before the gold tables it reads are fresh. The per-project cron schedules still exist
but are **PAUSED**: do not unpause them (the job would run twice). `forecasting_weekly` (Monday
08:00) and `platform_ops_retention` (Sunday 03:00) keep their own schedules.

![Orchestrator job flow](diagrams/orchestration-flow.svg)

| Task (job it runs) | Waits for | Why |
|---|---|---|
| `core` | - | shared dimensions every project joins |
| `sales` | core | |
| `store_ops` | sales | reads the sales store/hour/void facts |
| `inventory` | sales | reads the sales product-day fact |
| `crm` | store_ops | reads sales (member receipts); waits for `store_ops` only to keep two lanes |
| `scm` | inventory | reads sales and the inventory DC stock fact |
| `merchandising` | scm | reads sales, inventory and scm facts |
| `finance` | merchandising, store_ops | reads sales, inventory, scm, merchandising and store_ops |
| `retail_overview` | finance, crm | reads every domain's gold |
| `governance` | retail_overview | `run_if: ALL_DONE`: runs even after a failure, to re-assert the policies |

At most two project jobs run at once (a project job has up to two parallel tasks; Free Edition
allows five concurrent tasks per account). The SQL alerts moved to 08:30 UTC so
they read the finished batch; the simulator skips its ticks 05-08 UTC.

**Run it by hand** (PROD runs are normally scheduled; manual runs cost the daily quota):

```bash
cd projects/orchestration
databricks --profile free-edition bundle run -t prod retail_daily
databricks --profile free-edition bundle run -t prod retail_daily --params full_refresh=true  # after a Neon reseed
```

In DEV the job is unscheduled; run it the same way with `--profile dev -t dev` (it runs the
`[dev] <project>_daily` jobs, i.e. every project). To test one project use its own job.

**Rerun from a failed step.** Open the failed `retail_daily` run in **Workflows -> Runs** and
choose **Repair run**: select the failed task (its downstream tasks are listed, and stay
skipped until it passes) and run. Tasks that succeeded are not repeated. The repaired task
reruns the whole project job (ingestion is incremental, so this is safe). To rerun only one
project, run its own job (`databricks bundle run -t prod <project>_daily`), then repair or
rerun the orchestrator tasks below it.

**Backfill.** The jobs have no date parameter: silver and gold are rebuilt from bronze on every
run. To reload bronze from the source (after a Neon reseed or a data fix), run with
`full_refresh=true` as above. For one project only, run its job with
`--params full_refresh=true`, then repair the orchestrator run from the next task.

**When a job changes.** The orchestrator finds each job id by name at deploy time. If a project
job is deleted and recreated (rename, destructive deploy), redeploy the orchestration bundle
(**Deploy PROD**, project `orchestration`). A new project: add its `<name>_daily` as a variable
and a `run_job_task` in `projects/orchestration`, after the jobs it reads.

## Weekly forecast (forecasting)

The weekly job `forecasting_weekly` is not part of the CI deploy run (the runner starts
`<project>_daily`). Run it by hand after core and sales are fresh:

```bash
RUN_JOB=forecasting_weekly bash scripts/bundle.sh forecasting dev run
databricks bundle run -t dev forecasting_weekly --params full_refresh=true   # force a training run
```

Check `silver.forecasting_training_runs` (holdout accuracy, `registry_status`) and the About page of
the *Demand Forecast* dashboard (method: *model* or *seasonal naive*). Details:
[forecasting README](../projects/forecasting/README.md).

## Neon OLTP source (sales)

The source system is a simulated retail business (POS, CRM, merchandising, inventory, supply chain, HR, finance) in **Neon** (serverless
PostgreSQL, AWS us-east-2). Code: `simulator/` (see its README); workflow:
`.github/workflows/oltp-simulator.yml`.

| Neon branch | Written by | Read by | GitHub Environment | Databricks secret scope |
|---|---|---|---|---|
| `main` (the only one) | the simulator | Databricks DEV and PROD | `neon-prod` | `neon-prod` |

One branch on purpose: Neon free-plan child branches can expire (the old `dev` branch was
deleted automatically after a day, which broke its logins). DEV reading the production
source is safe because `lakehouse_ro` cannot write.

**Roles.** Creating the roles, the connection string and the secret scope is described in
[setup guide](setup.md#3-neon). `app_writer` owns database `sales` and is used
only by the simulator (`NEON_DATABASE_URL` in the GitHub environment `neon-prod`). `lakehouse_ro` is read-only on every simulator schema (`pos`, `mdm`, `merch`, `crm`, `inventory`, `scm`, `hr`, `finance`)
and is used only by Databricks (secret scope keys `host`, `database`, `user`, `password`).
Always copy the **direct** endpoint (connection pooling off); JDBC and DDL do not work reliably
through the `-pooler` endpoint.

> **Create the read-only role with SQL, never in the Neon console.** Neon makes every
> console-created role a member of `neon_superuser`, which can write to all data and create
> roles. A role created with `CREATE ROLE` has only what the migrations grant it.

Once, in the Neon **SQL Editor** on branch `main` (database `sales`):

```sql
CREATE ROLE lakehouse_ro WITH LOGIN PASSWORD '<strong password, 24+ random characters>';
```

Then put `lakehouse_ro` and its password in the Databricks secret scope
(`databricks secrets put-secret neon-prod user --string-value lakehouse_ro`, and
`... put-secret neon-prod password` at the prompt), and run `migrate`: migration V009 grants
`lakehouse_ro` read access.

**Schemas** (`simulator/sql/V001`-`V009`): `pos` (stores, products, transactions, lines,
traffic), `mdm` (master data), `merch` (prices, promotions, assortment), `crm` (customers,
loyalty, campaigns, tickets), `inventory` (stock movements, stock on hand, counts, lost sales),
`scm` (store orders, delivery orders, purchase orders, events, fulfilment, DC labour), `hr`
(employees, shifts) and `finance` (expenses, budget). Every table has `created_at` and a
trigger-maintained `updated_at` for watermark loads. Migrations are applied once, in order,
and recorded in `public.schema_migrations` with a checksum. Never edit an applied migration
once it is on Neon; add a new file.

**Simulator.** One command, `python -m simulator`, runs a 12-step daily loop (master data,
prices, traffic, sales, CRM, stock, replenishment, DC outbound, fulfilment, DC inbound,
staff, finance). It is deterministic: the same day always produces the same data, so reruns
and ticks are idempotent. Full description: [simulator/README.md](../simulator/README.md).

| Command | Use |
|---|---|
| `migrate` | create or update the schemas |
| `seed` | master data and every day from `--start-date` (default 2025-01-01) up to now; on a seeded database it resumes |
| `tick` | catch up to now (the scheduled run, every 2 hours) |
| `size` | database and table sizes; `--max-full-mb 300` fails if the extrapolated full history is too big |
| `reseed` | drop all simulator schemas and the migration log; needs `--database <name> --yes-i-mean-it` |

**First run** (Actions -> *OLTP simulator* -> Run workflow):

0. Create `lakehouse_ro` with SQL (see Roles above).
1. `migrate`, then `seed` (a few minutes; about 260 MB of data for 2025-01-01 to today).

After that the schedule runs `tick` every 2 hours, 09-21 UTC (GitHub runs schedules
best-effort, so some slots are skipped; each tick catches up to now).

**Start over.** Actions → *OLTP simulator* → Run workflow → command `reseed`, and type the
database name from `NEON_DATABASE_URL` in `confirm_database` (any other value is refused).
It drops every simulator schema and the migration log, then runs `migrate` + `seed` and
prints the size. Disable the workflow's schedule first, and reset downstream ingestion
afterwards (the bronze tables and watermarks hold the old data).

**Run it locally** (writes to the database in the URL, so use a throw-away Postgres):

```powershell
pip install -r simulator/requirements.txt
$env:NEON_DATABASE_URL = "postgresql://postgres@localhost:5432/postgres"
python -m simulator migrate
python -m simulator seed
python -m simulator tick --now 2026-12-03T15:00   # simulate a moment in time
python -m simulator reseed --database postgres --yes-i-mean-it
```

Tests: `pytest simulator` (the Postgres tests need `PG_TEST_URL`, a throw-away Postgres 16; CI
job *Simulator SQL (Postgres)*, which also runs a size gate: a full seed from 2025-01-01 to 2026-12-10 must stay under
300 MB; the source grows about 0.37 MB per simulated day after that).

**Check from Databricks:** the `lakehouse_ro` login can be tested with
`spark.read.format("jdbc")` and the `neon-prod` secret scope.
`has_table_privilege(current_user, 'pos.transactions', 'INSERT')` must return `false`.

## JDBC ingestion (sales)

The **Platform Ops** dashboard (`projects/platform_ops`) shows these tables: status and
freshness per table, volumes, run durations, failures and schema changes.

The `ingest_neon` task copies the Neon `pos` tables into `<catalog>.bronze.sales_pos_*`
(config: `projects/sales/src/ingestion/sources.yml`). Each run is logged in `<catalog>.ops`:

| Table | One row per | Use it to |
|---|---|---|
| `ingestion_runs` | table per run | see status, rows read/inserted/updated, watermark range, duration, error |
| `ingestion_watermarks` | source table | see how far each incremental table has loaded |
| `ingestion_sources` | source table | see how it loads: load type, keys, watermark column, lag (from `sources.yml`, refreshed every run) |
| `schema_changes` | detected column change | see what changed in the source and what was done |

```sql
SELECT source_table, status, rows_read, rows_inserted, rows_updated, watermark_to, error_message
FROM dev.ops.ingestion_runs ORDER BY started_at DESC LIMIT 20;
```

* **Rows appear with a delay of about 10 minutes.** Incremental reads skip rows younger
  than `watermark_lag_minutes`, so a source transaction that is still committing is not
  missed. The next run picks them up.
* **A failed run is safe to re-run.** The watermark only moves after the bronze write
  succeeds, appends skip keys already loaded, and updates are merges.
* **One table failing does not stop the others.** The task fails at the end and names the
  failed tables; `error_message` has the cause.
* **Reload everything** (e.g. after the Neon source was re-seeded): run the daily job with
  the parameter `full_refresh=true`, e.g.
  `databricks bundle run -t prod sales_daily --params full_refresh=true`. Every bronze table
  of that job is read again without watermarks and **replaced** (not merged), so rows that no
  longer exist in the source disappear. The watermark then restarts from the new data. To
  reload only some tables, run the entrypoint's `ingest` with `--full-refresh --tables=a,b`.
  To start a table from scratch otherwise, drop its bronze table and delete its row in
  `ops.ingestion_watermarks`.
* **Schema changes:** a new source column is added to bronze automatically (set
  `on_schema_change: fail` to stop instead); a removed column stays in bronze and is NULL for
  new rows; a changed type fails that table. Fix a type change by dropping the bronze table
  and its watermark row, then run a full refresh.
* The Databricks job log shows `[REDACTED]` wherever a secret value appears. The Neon
  database is called `sales`, so table names like `sales_pos_stores` print as
  `[REDACTED]_pos_stores`. Only the log display is affected.

## Data quality (DQX)

The `dq_silver` (bronze + silver, before gold) and `data_quality` (gold) tasks run the rules in `projects/sales/src/quality/dq_checks.yml` with
Databricks Labs DQX (pinned in the job's `dqx` environment) and logs every rule's result:

```sql
SELECT layer, table_name, rule, criticality, rows_checked, rows_failed, status
FROM dev.ops.dq_results ORDER BY checked_at DESC LIMIT 50;
SELECT table_name, rule, message, row_json FROM dev.ops.dq_failures ORDER BY checked_at DESC LIMIT 20;
```

* **Enforced rules stop the job.** A rule with `enforce: true` (error rules in silver or gold
  only) that FAILs fails its task after every result is logged: in `dq_silver` the job stops
  before gold is rebuilt, so the dashboards keep the last good numbers; in `data_quality`
  the job fails. Either way the failure email and the Platform Ops alert follow. Fix the
  data or the code, then re-run the job.
* **Everything else is report-only.** FAIL and WARN of other rules never fail the task; bronze
  is never enforced (it shows what the source sends). The task also fails when checks cannot
  run (status `ERROR`: bad rule, missing table, DQX error); the other tables are still
  checked.
* **Add a rule:** add a check under the table with a unique `name`, a plain-language
  `description` (shown on the dashboard; not passed to DQX), a `dimension` (`completeness`,
  `uniqueness`, `validity`, `accuracy`, `consistency`, `integrity` or `timeliness`; see the
  mapping on the dashboard's About page), `criticality` (`error` or `warn`) and a DQX `check` (`function` + `arguments`, see the
  [DQX check reference](https://databrickslabs.github.io/dqx/docs/reference/quality_checks/)).
  `is_in_list` reads bare strings as column names, so quote literals: `"'SALE'"`. The unit
  tests validate the file's structure; DQX validates the checks again at run time.
* **Dimension history:** rows logged before dimensions existed have `dimension` NULL; the
  dashboard shows each rule's current dimension for its whole history. Adding the column to
  an existing table: `ALTER TABLE <catalog>.ops.dq_results ADD COLUMN dimension STRING`
  (new tables get it automatically).
* **Expected today:** `sales_pos_transactions.store_id_present` FAILs on a few hundred receipts.
  The simulator writes them on purpose; silver drops them, so silver and gold pass.

## Grant or revoke data access

PROD gold data is protected by ABAC ([governance project](../projects/governance/README.md)).
Access is one row per user and region (or store) in `prod.governance.user_access`; a user
with no row sees nothing. Run these in the SQL editor as the owner. Changes apply on the next
query; no deploy is needed. Emails never go into Git.

### Add a dashboard viewer (consumer)

A business user who only views dashboards and asks Genie needs:

| What | Where | Done by |
|---|---|---|
| User in the workspace | **Settings → Identity and access → Users → Add user** | You, per user |
| **Consumer access** entitlement only | Group `users` → **Entitlements** (see below) | You, once |
| `Can use` on the SQL warehouse | Warehouse → **Permissions**: *All workspace users* | Already set |
| `CAN_VIEW` on PROD dashboards | `permissions:` of the `prod` target in each bundle | Bundle deploy |
| `SELECT` on `prod.semantic` | Grant to `account users` | Governance job |
| A row in `prod.governance.user_access` | SQL below | You, per user |

**Consumer only.** By default the `users` group has *Workspace access* and *Databricks SQL
access*, and every member inherits them, so ticking *Consumer access* on one user is not
enough. Once: open **Settings → Identity and access → Groups → `users` → Entitlements**, turn
off *Workspace access* and *Databricks SQL access*, and turn on *Consumer access*. Admins keep
full access. Put anyone who builds dashboards or queries in a separate group with *Workspace
access*. A consumer sees Databricks One (dashboards, Genie) only: no SQL editor, notebooks or
compute. Do not add *Databricks SQL access*: it makes the user an author.

Dashboards keep `embed_credentials: false` so queries run as the viewer and ABAC applies.
With `true`, every viewer would see all regions and costs as the owner.

Check with the second account: the dashboard shows only the granted regions, and the SQL
editor is not available.

### Access rows

Columns: `user_email, region, can_see_cost, note, granted_at, store_id`. Name the columns in
every INSERT (`store_id` was added last).

```sql
-- See who has access
SELECT * FROM prod.governance.user_access ORDER BY user_email, region, store_id;

-- Region manager: North and East, no costs
INSERT INTO prod.governance.user_access (user_email, region, can_see_cost, note, granted_at) VALUES
  ('someone@example.com', 'North', false, 'Region manager', current_timestamp()),
  ('someone@example.com', 'East',  false, 'Region manager', current_timestamp());

-- Store manager: one store (a second row per extra store), no costs
INSERT INTO prod.governance.user_access
  (user_email, region, can_see_cost, note, granted_at, store_id)
VALUES ('manager@example.com', 'North', false, 'Store manager', current_timestamp(), 'S012');

-- Full access (no filter): every region and store, with costs
INSERT INTO prod.governance.user_access (user_email, region, can_see_cost, note, granted_at)
VALUES ('finance@example.com', '*', true, 'Finance', current_timestamp());

-- Every region, no costs
INSERT INTO prod.governance.user_access (user_email, region, can_see_cost, note, granted_at)
VALUES ('someone@example.com', '*', false, 'Head office', current_timestamp());

-- Allow costs for an existing user
UPDATE prod.governance.user_access SET can_see_cost = true
WHERE lower(user_email) = lower('someone@example.com');

-- Remove one region or store / remove the user completely
DELETE FROM prod.governance.user_access
WHERE lower(user_email) = lower('someone@example.com') AND region = 'East';
DELETE FROM prod.governance.user_access
WHERE lower(user_email) = lower('manager@example.com') AND store_id = 'S012';
DELETE FROM prod.governance.user_access WHERE lower(user_email) = lower('someone@example.com');

-- Audit: who changed what, and when
DESCRIBE HISTORY prod.governance.user_access;
```

Who sees what:

| Row for the user | Tables with `store_id` (store facts, `dim_store`) | Tables with a region only (region/customer level) |
|---|---|---|
| `region = '*'` | every store | every region |
| `region = 'North'`, `store_id` empty or `*` | every store of North | North |
| `region = 'North'`, `store_id = 'S012'` | store S012 only | nothing (store managers get store facts only) |
| no row | nothing | nothing |

* `region` must match the store region exactly (`North`, `East`, `South`, `West`) or be `*`.
  For a store manager it is informational (the store's region); only `store_id` filters.
* A row with a `store_id` never widens to the region: it does not match region-wide rows,
  and it does not add the whole region. Tables without a `store_id` column (customer level,
  DC and location-keyed facts such as `fct_scm_fulfillment_day`, safety) are region-scoped only,
  so a store manager sees none of their rows.
* `can_see_cost` counts if any of the user's rows has it; costs are `cogs`, `cogs_py` and
  the gross-margin measures (all confidential columns).
* Removing a user from the workspace also removes their access; delete their rows too so
  the table stays accurate.
* The `dev` target gives `CAN_MANAGE` to group `users`, so consumers also see the `[dev]`
  dashboards. Move it to the authors group if that is not wanted.
* One-time per account (DEV and PROD): the governed tag `row_scope` needs the values
  `store_region` and `store` (see [setup](setup.md), step 2d) before the projects
  that tag store tables are deployed.

## Rotate tokens and passwords

Databricks tokens last 90 days; the weekly **Token expiry check** warns 14 days ahead. Steps
for the tokens and both Neon passwords: [secrets.md](secrets.md#rotate).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `401` / `invalid access token` in CI | Token expired or revoked. Rotate it (see above). The weekly **Token expiry check** warns 14 days ahead. |
| Email from a Platform Ops alert | Open the Platform Ops page named in the alert (Ingestion or Data quality). See [the alerts](../projects/platform_ops/README.md#alerts). |
| Email "job failed" from Databricks | PROD jobs email the deploying user on failure. Open the run link in the email; the failing task's output has the error. |
| `Path (C:/Program Files/Git/Workspace/...) doesn't start with '/'` | Git Bash rewrote a workspace path. Prefix the command with `MSYS_NO_PATHCONV=1`. |
| Deploy stops asking to confirm deleting or recreating resources | A destructive change was detected. Review it locally with `bash scripts/bundle.sh <p> dev deploy`. Only after review, run `databricks bundle deploy --auto-approve`. |
| `dq_silver` / `data_quality` fails with `enforced rule(s) failed` | A critical rule found bad data; the message names layer, table, rule and rows. See the failing rows on Platform Ops → Data quality → sample failing rows, fix the cause, re-run the job. |
| `data_quality` fails with `checks could not run for: …` | See `error_message` in `ops.dq_results` (status `ERROR`). Usually a rule DQX rejects or a table that does not exist yet. |
| Job fails in `quality_checks` | The failing check is printed in the task output. KPI mismatches mean the metric view and `src/sales/kpis.py` disagree. |
| `verify` fails on a widget | The printed SQL is exactly what the widget runs. A missing measure or dimension means the dashboard and the metric view are out of sync. |
| Compute stopped for the day | The Free Edition fair-use quota is used up. Wait until the next day. |
| `governance_daily`: `untagged columns, nothing granted` | A gold table has a `region` or `cogs…` column without a tag. Add `column_tags` for it in `tables.yml`, run the project job, then the governance job. |
| A user sees an empty dashboard in PROD | Deny by default: add them to `prod.governance.user_access` (see above). |
| `prod is deployed by CI only` | Intentional. Use the *Deploy PROD* workflow. |
| `ingest_neon`: `SchemaDriftError … TYPE_CHANGED` | A source column changed type. Drop that bronze table and its `ops.ingestion_watermarks` row, then run with `--full-refresh --tables=<table>`. |
| `ingest_neon`: `connection attempt failed` / timeout | Neon compute waking up or the secret scope points at a wrong host. Re-run; check `databricks secrets list-secrets neon-prod`. |
| `ingest_neon`: `Secret does not exist with scope: neon-prod` | The scope or a key is missing. Create it ([setup guide](setup.md#4-databricks-secret-scope)). |
| Databricks: `permission denied for schema pos` | Migration V009 has not run on that branch (it grants `lakehouse_ro`). Run `migrate` for that target. |
| `relation "pos.…" does not exist` from the simulator | The schema is missing on that Neon branch. Run the workflow with `migrate`, then `seed`. |
| `pos.transactions is empty; run seed first` | `tick` needs history. Run `seed` once for that branch. |
| `migration V… was edited after it was applied` | An applied SQL file changed. Revert it and add a new `V<NNN>__*.sql` instead. |
| `password authentication failed` (simulator or `ingest_neon`) | The Neon branch was deleted, reset or its password changed. Reset the role's password on branch `main`, then update GitHub `neon-prod` → `NEON_DATABASE_URL` (app_writer) or Databricks `neon-prod` → `password` (lakehouse_ro). |
| Simulator: `connection timeout` | The Neon compute was waking from scale-to-zero or the URL points at `-pooler`. Retry; use the direct endpoint. |

## DEV workspace

DEV runs in a second Free Edition workspace (its own metastore): one metastore allows
500 tables/views, too few for DEV and PROD together. PROD stays in the original workspace.

One-time setup, in order:

1. Create a second Databricks Free Edition account (another e-mail) and open its workspace.
2. In that workspace: **Settings → Developer → Access tokens** and generate two tokens,
   `local-cli` and `github-ci-dev`. Never paste a token in a file or chat.
3. CLI profile `dev`: `databricks configure --profile dev` (workspace URL + `local-cli` token),
   check with `bash scripts/bundle.sh core dev whoami`.
4. Create the catalog `dev` in the UI (**Catalog → Create catalog**, Default Storage): Free
   Edition cannot create managed catalogs from the CLI. Then `bash scripts/setup_dev_workspace.sh`
   (idempotent): checks the catalog, creates the schemas and the secret scope `neon-dev`, and
   prints the next commands.

5. Store the Neon login, same read-only `lakehouse_ro` as PROD (the script prints the exact
   commands; you type the values): `databricks --profile dev secrets put-secret neon-dev host|database|user|password`.
   Delta Sharing from PROD (once, in the UI; no ids or hosts are stored in the repo):
   * PROD workspace: enable external sharing on the metastore (**Catalog → Settings**); create
     the share `prod_bronze` containing the schema `prod.bronze`.
   * DEV workspace: copy the metastore sharing identifier (`<cloud:region:uuid>`, from
     **Catalog → Delta Sharing → Share my data**). PROD: create recipient `dev_workspace` (type
     Databricks, that identifier) and grant it `SELECT` on the share `prod_bronze`.
   * DEV: **Catalog → Delta Sharing → Shared with me** shows the provider. Create the catalog:
     `databricks --profile dev catalogs create prod_share --provider-name <provider> --share-name prod_bronze`.
   * Check in the DEV SQL editor: `SELECT count(*) FROM prod_share.bronze.<a bronze table>`.
6. GitHub repository secrets `DEV_DATABRICKS_HOST` (URL of the new workspace) and
   `DEV_DATABRICKS_TOKEN` (the `github-ci-dev` token). `DATABRICKS_HOST` and
   `DATABRICKS_TOKEN` stay the PROD workspace.
7. First DEV build, one project at a time (each needs the previous silver/gold tables):
   `core → sales → store_ops → inventory → scm → merchandising → finance → crm → forecasting → governance → platform_ops`
   with `bash scripts/bundle.sh <project> dev deploy && bash scripts/bundle.sh <project> dev run`
   (or **Actions → Deploy DEV** with `all`). The first run clones DEV bronze from `prod_share`
   (Neon only for sources PROD lacks); later runs keep it frozen. Pace the runs: the Free Edition
   daily compute limit applies to this workspace too.
8. Clean up the old `dev` catalog in the PROD workspace. **Manual, needs your approval, not
   automated.** Only after step 7 is green and DEV dashboards are checked:
   `DROP CATALOG dev CASCADE` in the PROD workspace SQL editor, and delete the folder
   `/Workspace/databricks-platform/dev` and the `[dev]` jobs and dashboards there. Check
   twice that you run it in the PROD workspace profile (`free-edition`), and that the
   catalog name is `dev`, not `prod`.

Notes: DEV has no ABAC policies (PROD only). DEV reads PROD data only through the read-only share
`prod_share`, never the `prod` catalog.
Tokens of both workspaces are checked weekly by the Token expiry workflow.
