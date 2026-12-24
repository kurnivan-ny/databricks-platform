# Runbook

Commands for running the platform day to day. Run them from the
repository root in Git Bash (Windows) or any POSIX shell. First install: [setup guide](setup.md).

## What runs when

| What | When (UTC) | Where defined |
|---|---|---|
| Simulator `tick` (new source data) | every 2 hours, 09-21; skipped 05-08 (inside the PROD batch) | `.github/workflows/oltp-simulator.yml` |
| Job `retail_daily` (every project job, in order) | daily 05:45, PROD only | [orchestration](../projects/orchestration/README.md) |
| Job `forecasting_weekly` | Mondays 08:00, PROD only | [forecasting](../projects/forecasting/README.md) |
| Job `platform_ops_retention` | Sundays 03:00, PROD only | [platform_ops](../projects/platform_ops/README.md#retention) |
| SQL alerts, Platform Ops | daily 08:30 | [platform_ops](../projects/platform_ops/README.md#alerts) |
| SQL alerts, Retail Overview | daily 08:35 and 08:40 (after the batch) | [retail_overview](../projects/retail_overview/README.md#alerts) |
| Workflow *Token expiry check* | Mondays 07:00 | [secrets](secrets.md#rotate) |

The per-project cron schedules are paused. DEV runs nothing by itself.

Contents:

* [Local setup](#local-setup)
* [Deploy, run and verify](#deploy-run-and-verify-a-project)
* [Release to PROD](#release-to-prod)
* [Roll back](#roll-back-a-project)
* [Change tables, KPIs or a dashboard](#change-tables-kpis-or-the-dashboard)
* [Add a project](#add-a-project)
* [Daily PROD batch](#daily-prod-batch-orchestration)
* [Weekly forecast](#weekly-forecast-forecasting)
* [Neon OLTP source](#neon-oltp-source)
* [JDBC ingestion](#jdbc-ingestion)
* [Data quality](#data-quality-dqx)
* [Grant or revoke access](#grant-or-revoke-data-access)
* [Troubleshooting](#troubleshooting)
* [DEV workspace](#dev-workspace)

## Local setup

Day to day you only need `.venv/Scripts/python -m pytest` (no workspace needed).

DEV and PROD are two Databricks workspaces. `scripts/bundle.sh` picks the CLI profile by target:
`dev` uses profile `dev` (`DATABRICKS_DEV_PROFILE` overrides), `prod` uses `free-edition`
(`DATABRICKS_PROD_PROFILE` overrides). An exported `DATABRICKS_CONFIG_PROFILE` is ignored there; with
`DATABRICKS_HOST` set (CI) no profile is used. For the `databricks` CLI outside `bundle.sh`, pass
`--profile`. `bash scripts/bundle.sh core dev whoami` shows which workspace a target talks to.

## Deploy, run and verify a project

`scripts/bundle.sh <project> <dev|prod> <command>` is the one entry point for people and CI.

| Command | What it does |
|---|---|
| `validate` | renders dashboard templates, then `databricks bundle validate` |
| `deploy` | renders, then `databricks bundle deploy` (stops on destructive changes) |
| `run` | runs the project job `<project>_daily` (`forecasting_weekly` for forecasting) and waits; skipped for a bundle without a job |
| `verify` | runs every widget query of the deployed dashboard, then the project's `verify.py` if it has one (governance: policies and tags) |
| `summary` | shows deployed resources and their URLs |
| `capture-dashboard <key>` | pulls UI edits of a DEV dashboard back into its JSON (to explore; business dashboards are generated from their spec) |
| `destroy` | removes the deployment (refused for prod unless `ALLOW_PROD_DESTROY=1`) |

```bash
bash scripts/bundle.sh sales dev deploy
bash scripts/bundle.sh sales dev run
bash scripts/bundle.sh sales dev verify
```

Deployments land in `/Workspace/databricks-platform/<target>/<project>`. DEV is shared: every pull request
deploys its changed projects there when CI passes, so the latest deploy wins. **Do not deploy an unmerged
branch to DEV by hand while a pull request's CI is running.** To put DEV back to `main`, run **Actions →
Deploy DEV** with `all`.

### DEV data

DEV bronze is a frozen `DEEP CLONE` of PROD bronze, read through the Delta Sharing catalog
`prod_share` (the share covers the whole schema `prod.bronze`). A run keeps the bronze tables DEV already
has; tables it lacks are cloned from `prod_share`; sources PROD does not have yet are ingested from Neon
(scope `neon-dev`). Silver, gold and metric views are rebuilt on every run, so DEV numbers only change when
the code changes. To refresh (re-clone everything from PROD):

```bash
cd projects/sales
databricks --profile dev bundle run -t dev sales_daily --params refresh_bronze_snapshot=true
```

After a Neon reseed, refresh with `full_refresh=true` as for PROD.

## Release to PROD

1. Open a pull request into `main`; CI passes and DEV is deployed from it. Check DEV.
2. Merge it. **Deploy PROD** starts and waits in the `prod` environment.
3. In GitHub, open **Actions → Deploy PROD → Review deployments** and approve.
4. The workflow deploys, runs the job, verifies the dashboard and tags `release/<project>/<timestamp>`.

## Roll back a project

1. List the rollback points: `git fetch --tags` and `git tag -l 'release/sales/*' --sort=-creatordate`.
2. **Actions → Deploy PROD → Run workflow**: `project = sales`, `ref = release/sales/<timestamp>`.
3. Approve the run. It restores the code, job, dashboard and metric views of that release.
4. Revert the faulty change on `main`, or the next merge that touches the project deploys it again.

Data is not rolled back. To restore a table use Delta time travel, e.g.
`RESTORE TABLE prod.gold.fct_sales_store_month TO VERSION AS OF <n>`.

## Change tables, KPIs or the dashboard

Before pushing run `.venv/Scripts/python -m pytest`: it checks that every dashboard field exists in the
metric views, that every table reads only tables built before it, and the platform rules of every project.

| Change | Steps |
|---|---|
| Source table | Add an entry to `src/ingestion/sources.yml` (source, target, `load`, `keys`, `watermark`; `schema:` for a source outside the project's default Neon schema), then a silver `SELECT` that reads it. |
| Table | Add or edit a `SELECT` file under `src/tables/<layer>/` and its entry in `src/tables/tables.yml`. Tables build top to bottom. List last-year columns under `prior_year:` (the builder adds `*_py`). Silver `expect_or_drop` lists must equal the bronze DQX value lists (a test checks it). |
| KPI | 1. Add or edit it in `catalog/kpis.yml` (one name, one label) and run `python scripts/build_kpi_docs.py generate`. 2. Write the measure **once** in `src/metric_views/*.yaml` with `compare: py \| yoy \| yoy_pts`; `<kpi>_py` and `<kpi>_yoy` are generated (`py_expr` if last year cannot be derived from `expr`). 3. Review the pinned measures: `UPDATE_SNAPSHOTS=1 .venv/Scripts/python -m pytest shared/tests/test_metric_view_snapshot.py`. 4. Sales only: the matching function in `src/sales/kpis.py`. 5. Add the formula to [KPI definitions](kpi-definitions.md) if it needs more than the catalog line. |
| Metric views | `publish-metric-views` creates `<catalog>.semantic` and publishes every `src/metric_views/*.yaml` there. Business users and dashboards query this schema; `${semantic_schema}` works inside the files. |
| Rename or remove a table or view | Renaming does not drop the old object. List it under `retire:` in `tables.yml` (`{schema: gold, name: old_name, type: table}`) or in `src/metric_views/retire.yml`. The job drops it `IF EXISTS` after the build. Add it only once the replacement is live; remove the entry after PROD has run it. |
| Compare old and new metric views | `python scripts/reconcile_metric_views.py --pair dev.gold.<view>=dev.semantic.<view>`. It compares every shared measure by month, region and store (tolerance 1e-6) and exits 1 on a mismatch. |
| Data status on a dashboard | Add `- {data_status: <project>}` to the spec `datasets:`. It reads `<catalog>.semantic.data_status`, which the governance job (re)creates. Project-specific rows live in a view `src/metric_views/<project>_data_coverage.sql`. |
| Protected column | A gold column named `region` or `cogs...`, or any cost column, needs `column_tags` in `tables.yml` ([governance](../projects/governance/README.md#adding-a-protected-column)). Confidential money columns are listed in `REQUIRED_TAGS` in `shared/python/platform_common/governance.py`. |
| Dashboard | Edit `dashboards/<name>.spec.yml`, run `python scripts/build_dashboards.py generate`, deploy and verify in DEV, commit the spec and the JSON ([dashboard guide](dashboards.md#2-change-a-dashboard)). |
| Deploy order | CI deploys `core`, then `sales`, then the rest alphabetically, then `governance`, `platform_ops` and `orchestration` (`DEPLOY_FIRST` / `DEPLOY_LAST` in `scripts/changed_projects.py`). |

### Object budget

One Free Edition metastore holds at most 500 objects (tables, views, metric views). Prefer
extending an existing fact or metric view to adding a new one; the *Storage & optimization* page of
Platform Usage & Governance shows the count.

## Add a project

1. `bash scripts/new_project.sh <name>` copies `templates/project` to `projects/<name>` with the job
   `<name>_daily` from the shared factory, the shared entrypoint, frozen DEV bronze and failure email.
2. Fill in every `TODO(new-project)` marker the script lists: sources, SQL, quality rules, metric view, job
   description, README. Add the job to the orchestrator (`projects/orchestration`), after the jobs it reads.
   `pytest shared/tests/test_projects.py` fails until none is left.
3. New source data needs a simulator migration and read grants for `lakehouse_ro` (see
   [Neon OLTP source](#neon-oltp-source)).
4. Optional: a dashboard (spec + `resources/dashboard.yml`) or a Genie space, as in `projects/sales`.
5. Open a pull request. CI detects the project, deploys it to DEV; merging deploys it to PROD.

## Daily PROD batch (orchestration)

PROD runs one scheduled job, `retail_daily`. It starts each project job in dependency order (task
order and reasons: [orchestration README](../projects/orchestration/README.md)); the per-project
schedules stay paused (unpausing one runs that project twice).

![Orchestrator job flow](diagrams/orchestration-flow.svg)

Run it by hand (manual runs cost daily quota):

```bash
cd projects/orchestration
databricks --profile free-edition bundle run -t prod retail_daily
databricks --profile free-edition bundle run -t prod retail_daily --params full_refresh=true  # after a Neon reseed
```

In DEV use `--profile dev -t dev`; it runs every `[dev] <project>_daily` job. To test one project, run its
own job.

* Rerun from a failed step. Open the failed run in **Workflows → Runs** and choose **Repair run**: select
  the failed task and run. Succeeded tasks are not repeated; downstream tasks stay skipped until it passes.
  The repaired task reruns the whole project job (ingestion is incremental, so this is safe).
* Backfill. The jobs have no date parameter: silver and gold are rebuilt from bronze on every run. To
  reload bronze from the source (after a Neon reseed or a data fix) use `full_refresh=true`. For one project,
  run its job with `--params full_refresh=true`, then repair the orchestrator run from the next task.
* When a job changes. The orchestrator finds each job id by name at deploy time. If a project job is
  deleted and recreated, redeploy `orchestration` (**Deploy PROD**, project `orchestration`).

## Weekly forecast (forecasting)

`forecasting_weekly` is not part of the CI run (the runner looks for `<project>_daily`, and falls back to
`<project>_weekly`). Run it by hand after `core`, `sales`, `inventory` and `scm` are fresh:

```bash
RUN_JOB=forecasting_weekly bash scripts/bundle.sh forecasting dev run
databricks --profile dev bundle run -t dev forecasting_weekly --params full_refresh=true   # train again, rebuild the backtest
```

Check `silver.forecasting_training_runs` and the About page of *Demand Forecast*. Details:
[forecasting README](../projects/forecasting/README.md).

## Neon OLTP source

The source is a simulated retail business in Neon (PostgreSQL, AWS us-east-2) with one branch, `main`.
Code and commands: [simulator README](../simulator/README.md); workflow: `oltp-simulator.yml`.

| Login | Used by | Stored in |
|---|---|---|
| `app_writer` (owns database `sales`) | the simulator | GitHub environment `neon-prod` → `NEON_DATABASE_URL` |
| `lakehouse_ro` (read-only on every simulator schema) | Databricks | secret scopes `neon-prod` (PROD) and `neon-dev` (DEV): `host`, `database`, `user`, `password` |

There is one branch because child branches on the Neon free plan can expire, and their logins with them.
DEV can read the same source because `lakehouse_ro` cannot write. Always use the direct endpoint (no `-pooler`).

> **Create the read-only role with SQL, never in the Neon console.** The console makes every role a member
> of `neon_superuser`, which can write everything. A role from `CREATE ROLE` has only what the migrations
> grant ([setup step 3](setup.md#3-neon)).

Schemas: `pos`, `mdm`, `merch`, `crm`, `inventory`, `scm`, `hr`, `finance` (tables:
[data contracts](data-contracts.md#2-source-contracts-neon)). Migrations (`simulator/sql/V*.sql`) are applied
once, in order, and recorded in `public.schema_migrations` with a checksum. **Never edit an applied
migration; add a new file.**

| Simulator command | Use |
|---|---|
| `migrate` | create or update the schemas |
| `seed` | master data and every day from `--start-date` (default 2025-01-01) up to now; resumes on a seeded database |
| `tick` | catch up to now (the scheduled run) |
| `size` | database and table sizes; `--max-full-mb 300` fails if the extrapolated full history is too big |
| `reseed` | drop all simulator schemas and the migration log; needs `--database <name> --yes-i-mean-it` |

First run: Actions → *OLTP simulator* → Run workflow: `migrate`, then `seed` (a few minutes, about
260 MB). After that `tick` runs by schedule (GitHub skips some slots; each tick catches up).

A failed run shows the kind of error and the table on its summary page; the full message is in the log of the
*Run simulator* step. The next tick catches up, so act only when several runs in a row fail.

Start over: run the workflow with `reseed` and type the database name in `confirm_database`. Disable the
workflow schedule first. Afterwards reload bronze: run the PROD batch with `full_refresh=true`, then refresh
DEV bronze (see DEV data above).

Locally (use a throw-away Postgres, never Neon): set `NEON_DATABASE_URL` to it and run
`python -m simulator migrate`, `seed`, `tick --now 2026-12-03T15:00`. Tests: `pytest simulator` (Postgres
tests need `PG_TEST_URL`); CI also runs a size gate: a full seed must stay under 300 MB.

## JDBC ingestion

The `ingest_neon` task copies Neon tables into `<catalog>.bronze` as configured in
`projects/<project>/src/ingestion/sources.yml`. Every run is logged in `<catalog>.ops`:

| Table | One row per | Use it to |
|---|---|---|
| `ingestion_runs` | table per run | see status, rows read/inserted/updated, watermark range, duration, error |
| `ingestion_watermarks` | source table | see how far each incremental table has loaded |
| `ingestion_sources` | source table | see how it loads: load type, keys, watermark column, lag |
| `schema_changes` | detected column change | see what changed in the source and what was done |

```sql
SELECT source_table, status, rows_read, rows_inserted, rows_updated, watermark_to, error_message
FROM prod.ops.ingestion_runs ORDER BY started_at DESC LIMIT 20;
```

The Platform Ops dashboard shows the same data (status, freshness, volume, failures).

* Rows appear after about 10 minutes. Incremental reads skip rows younger than
  `watermark_lag_minutes`, so a transaction still committing is not missed.
* A failed run is safe to re-run. The watermark moves only after the bronze write succeeds; appends skip
  loaded keys; updates are merges.
* One failing table does not stop the others. The task fails at the end and names them.
* Reload everything (after a Neon reseed): run the job with `full_refresh=true`, e.g.
  `databricks bundle run -t prod sales_daily --params full_refresh=true`. Every bronze table of that job is
  replaced without watermarks. To reload only some tables, run the entrypoint's `ingest` with
  `--full-refresh --tables=a,b`.
* Schema changes: a new source column is added to bronze (`on_schema_change: fail` stops instead); a
  removed column stays and is NULL; a changed type fails that table. Fix it by dropping the bronze table and
  its watermark row, then a full refresh.
* Job logs show `[REDACTED]` wherever a secret value appears. The database is named `sales`, so
  `sales_pos_stores` prints as `[REDACTED]_pos_stores`; only the log is affected.

## Data quality (DQX)

The `dq_silver` task (bronze and silver, before gold) and the `data_quality` task (gold) run the rules in
`projects/<project>/src/quality/dq_checks.yml` with Databricks Labs DQX and log every result:

```sql
SELECT layer, table_name, rule, criticality, rows_checked, rows_failed, status
FROM prod.ops.dq_results ORDER BY checked_at DESC LIMIT 50;
SELECT table_name, rule, message, row_json FROM prod.ops.dq_failures ORDER BY checked_at DESC LIMIT 20;
```

* Enforced rules stop the job. A rule with `enforce: true` (error rules in silver or gold only) that
  fails fails its task after all results are logged. In `dq_silver` the job stops before gold is rebuilt, so
  dashboards keep the last good numbers. Fix the data or the code, then re-run.
* Everything else is report-only. Bronze is never enforced. The task also fails when checks cannot run
  (status `ERROR`); the other tables are still checked.
* Add a rule: add a check under the table with a unique `name`, a plain `description`, a `dimension`
  (`completeness`, `uniqueness`, `validity`, `accuracy`, `consistency`, `integrity`, `timeliness`),
  `criticality` (`error` or `warn`) and a DQX `check` (`function` + `arguments`, see the
  [DQX reference](https://databrickslabs.github.io/dqx/docs/reference/quality_checks/)). `is_in_list` reads
  bare strings as column names, so quote literals: `"'SALE'"`.
* Expected: `sales_pos_transactions.store_id_present` FAILs on a few hundred receipts. The simulator
  writes them on purpose; silver drops them, so silver and gold pass.

## Grant or revoke data access

PROD data is protected by ABAC ([governance](../projects/governance/README.md)). Access is one row per user
and region (or store) in `prod.governance.user_access`; a user with no row sees nothing. Run the SQL below in
the PROD SQL editor as the owner. Changes apply on the next query; no deploy is needed. Emails never go into
Git.

### Add a dashboard viewer

| What | Where | Done by |
|---|---|---|
| User in the workspace | **Settings → Identity and access → Users → Add user** | you, per user |
| Consumer access entitlement only | group `users` → **Entitlements** (below) | you, once |
| `Can use` on the SQL warehouse | Warehouse → **Permissions**: *All workspace users* | already set |
| `CAN_VIEW` on PROD dashboards | `permissions:` of the `prod` target | bundle deploy |
| `SELECT` on `prod.semantic` | grant to `account users` | governance job |
| A row in `prod.governance.user_access` | SQL below | you, per user |

The `users` group has *Workspace access* and *Databricks SQL access* by default and every
member inherits them. Once: **Settings → Identity and access → Groups → `users` → Entitlements**, turn off
those two and turn on *Consumer access*. Admins keep full access; put authors in a separate group. A consumer
sees dashboards and Genie only. Do not add *Databricks SQL access*: it makes the user an author.

Dashboards keep `embed_credentials: false` so queries run as the viewer and ABAC applies.

### Access rows

Columns: `user_email, region, can_see_cost, note, granted_at, store_id`. Name the columns in every INSERT.

```sql
-- See who has access
SELECT * FROM prod.governance.user_access ORDER BY user_email, region, store_id;

-- Region manager: North and East, no costs
INSERT INTO prod.governance.user_access (user_email, region, can_see_cost, note, granted_at) VALUES
  ('someone@example.com', 'North', false, 'Region manager', current_timestamp()),
  ('someone@example.com', 'East',  false, 'Region manager', current_timestamp());

-- Store manager: one store (one more row per extra store), no costs
INSERT INTO prod.governance.user_access
  (user_email, region, can_see_cost, note, granted_at, store_id)
VALUES ('manager@example.com', 'North', false, 'Store manager', current_timestamp(), 'S012');

-- Full access: every region and store, with costs
INSERT INTO prod.governance.user_access (user_email, region, can_see_cost, note, granted_at)
VALUES ('finance@example.com', '*', true, 'Finance', current_timestamp());

-- Allow costs for an existing user
UPDATE prod.governance.user_access SET can_see_cost = true
WHERE lower(user_email) = lower('someone@example.com');

-- Remove one region, one store, or the user completely
DELETE FROM prod.governance.user_access
WHERE lower(user_email) = lower('someone@example.com') AND region = 'East';
DELETE FROM prod.governance.user_access
WHERE lower(user_email) = lower('manager@example.com') AND store_id = 'S012';
DELETE FROM prod.governance.user_access WHERE lower(user_email) = lower('someone@example.com');

-- Audit: who changed what, and when
DESCRIBE HISTORY prod.governance.user_access;
```

| Row for the user | Tables with `store_id` (store facts, `dim_store`) | Tables with a region only |
|---|---|---|
| `region = '*'` | every store | every region |
| `region = 'North'`, `store_id` empty or `*` | every store of North | North |
| `region = 'North'`, `store_id = 'S012'` | store S012 only | nothing |
| no row | nothing | nothing |

* `region` must match the store region exactly (`North`, `East`, `South`, `West`) or be `*`. For a store
  manager it is informational; only `store_id` filters.
* A row with a `store_id` never widens to the region. Tables without a `store_id` column (customer level, DC
  and location-keyed facts) are region-scoped only, so a store manager sees none of their rows.
* `can_see_cost` counts if any of the user's rows has it. Costs are the `confidential` columns (COGS,
  margins, profit, stock value, cash differences, rafaksi, ...).
* Removing a user from the workspace also removes their access; delete their rows too.
* The governed tag `row_scope` needs the values `region`, `store_region` and `store` in each account (DEV and
  PROD) before projects that tag store tables are deployed ([setup step 2d](setup.md#2-databricks)).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `401` / `invalid access token` in CI | Token expired or revoked. [Rotate it](secrets.md#rotate). |
| Email from a Platform Ops alert | Open the page named in the alert (Ingestion or Data quality). See [the alerts](../projects/platform_ops/README.md#alerts). |
| Email "job failed" | PROD jobs email the deploying user. Open the run link; the failing task's output has the error. |
| `Path (C:/Program Files/Git/Workspace/...) doesn't start with '/'` | Git Bash rewrote a workspace path. Prefix the command with `MSYS_NO_PATHCONV=1`. |
| Deploy asks to confirm deleting or recreating resources | A destructive change was detected. Review it locally with `bash scripts/bundle.sh <p> dev deploy`. Only after review run `databricks bundle deploy --auto-approve`. |
| `dq_silver` / `data_quality`: `enforced rule(s) failed` | The message names layer, table, rule and rows. See Platform Ops → Data quality → sample failing rows, fix the cause, re-run. |
| `data_quality`: `checks could not run for: ...` | See `error_message` in `ops.dq_results` (status `ERROR`): a rule DQX rejects or a table that does not exist yet. |
| `quality_checks` fails | The failing check is printed in the task output. A KPI mismatch means a metric view and its Python reference disagree; a gold-vs-silver mismatch means a build bug. |
| `verify` fails on a widget | The printed SQL is what the widget runs. A missing measure or dimension means dashboard and metric view are out of sync. |
| Compute stopped, HTTP 403 "organization cancelled", or warehouse "free daily limit" | The Free Edition daily compute quota is used up. Wait for the next day; pace DEV runs. |
| Catalog or table creation fails near 500 objects | The metastore object limit. See *Object budget* above; drop retired objects. |
| `governance_daily`: `untagged columns, nothing granted` | A gold column named `region` or `cogs...` has no tag. Add `column_tags` in `tables.yml`, run the project job, then the governance job. |
| Governance: tag value not allowed | The governed tag `row_scope` lacks `store_region` or `store` in that account. [Setup step 2d](setup.md#2-databricks). |
| A user sees an empty dashboard in PROD | Deny by default: add them to `prod.governance.user_access`. |
| `prod is deployed by CI only` | Intentional. Use the *Deploy PROD* workflow. |
| `ingest_neon`: `SchemaDriftError ... TYPE_CHANGED` | A source column changed type. Drop that bronze table and its `ops.ingestion_watermarks` row, then run with `--full-refresh --tables=<table>`. |
| `ingest_neon`: connection failed / timeout | Neon compute waking from scale-to-zero (about 15 s), or a wrong host in the scope. Re-run; check `databricks secrets list-secrets neon-prod`. |
| `ingest_neon`: `Secret does not exist with scope: neon-prod` (or `neon-dev`) | The scope or a key is missing in that workspace ([setup step 4](setup.md#4-databricks-secret-scope)). |
| `permission denied for schema pos` | A migration that grants `lakehouse_ro` has not run. Run the simulator with `migrate`. |
| `relation "pos...." does not exist` or `pos.transactions is empty; run seed first` | Run the simulator workflow with `migrate`, then `seed`. |
| `migration V... was edited after it was applied` | Revert the file and add a new `V<NNN>__*.sql`. |
| `password authentication failed` | Reset the role's password in Neon, then update `NEON_DATABASE_URL` (`app_writer`) or the secret scope `password` (`lakehouse_ro`). |
| `retail_daily` stuck on a task | Check that project's own job run; then **Repair run** ([above](#daily-prod-batch-orchestration)). |

## DEV workspace

DEV runs in a second Free Edition workspace (its own metastore), because one metastore holds only 500
objects. One-time setup, in order:

1. Create a second Databricks Free Edition account (another e-mail) and open its workspace.
2. **Settings → Developer → Access tokens**: generate `local-cli` and `github-ci-dev`. Never paste a token
   in a file or chat.
3. CLI profile `dev`: `databricks configure --profile dev` (URL and `local-cli` token); check with
   `bash scripts/bundle.sh core dev whoami`.
4. Create the catalog `dev` in the UI (**Catalog → Create catalog**, Default Storage); Free Edition cannot
   create managed catalogs from the CLI. Then run `bash scripts/setup_dev_workspace.sh` (safe to repeat): it
   checks the catalog, creates the schemas and the secret scope `neon-dev`, and prints the next commands.
5. Store the same read-only Neon login as PROD in `neon-dev` (`host`, `database`, `user`, `password`; the
   script prints the commands). Create the governed tags in this account too ([setup step 2d](setup.md#2-databricks)).
6. Delta Sharing from PROD (once, in the UI; no ids or hosts go into the repository):
   * PROD: enable external sharing on the metastore (**Catalog → Settings**); create the share `prod_bronze`
     containing the schema `prod.bronze`.
   * DEV: copy the metastore sharing identifier (**Catalog → Delta Sharing → Share my data**). PROD: create
     recipient `dev_workspace` (type Databricks) with it and grant it `SELECT` on `prod_bronze`.
   * DEV: **Delta Sharing → Shared with me** shows the provider. Create the catalog:
     `databricks --profile dev catalogs create prod_share --provider-name <provider> --share-name prod_bronze`.
   * Check in the DEV SQL editor: `SELECT count(*) FROM prod_share.bronze.<a bronze table>`.
7. GitHub repository secrets `DEV_DATABRICKS_HOST` and `DEV_DATABRICKS_TOKEN` (the `github-ci-dev` token).
   `DATABRICKS_HOST` and `DATABRICKS_TOKEN` stay PROD.
8. First DEV build, one project at a time (each needs the previous silver and gold tables; finance reads
   the rafaksi claims of merchandising):
   `core → sales → store_ops → inventory → scm → merchandising → finance → crm → forecasting → retail_overview → governance → platform_ops → orchestration`
   with `bash scripts/bundle.sh <project> dev deploy && bash scripts/bundle.sh <project> dev run` (or
   **Actions → Deploy DEV** with `all`). The first run clones DEV bronze from `prod_share`. Pace the runs: the
   daily compute limit applies to this workspace too.

Notes: DEV has no ABAC policies (PROD only). DEV reads PROD data only through the read-only share
`prod_share`, never the `prod` catalog. The weekly *Token expiry check* covers both workspaces.
