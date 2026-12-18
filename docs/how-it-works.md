# How it works (beginner guide)

A plain-language tour of the platform: where the code goes, what happens in Databricks, and
how `databricks.yml` and the bundle resources fit together. For the detailed design
decisions, see [architecture.md](architecture.md); to install everything, the
[setup guide](setup.md).

1. [The big picture](#1-the-big-picture)
2. [DEV and PROD](#2-dev-and-prod)
3. [How one change travels](#3-how-one-change-travels)
4. [What happens inside Databricks](#4-what-happens-inside-databricks)
5. [What a bundle is](#5-what-a-bundle-is)
6. [`databricks.yml`, section by section](#6-databricksyml-section-by-section)
7. [The resource files](#7-the-resource-files)
8. [What else a bundle can deploy](#8-what-else-a-bundle-can-deploy)
9. [What `bundle deploy` actually does](#9-what-bundle-deploy-actually-does)
10. [Commands you will use](#10-commands-you-will-use)
11. [Safety features](#11-safety-features)
12. [Glossary](#12-glossary)

## 1. The big picture

There are three places, and your code moves through them in order:

```text
 1. YOUR LAPTOP            2. GITHUB                       3. DATABRICKS
 ───────────────           ─────────────────────           ──────────────────────────
 write SQL / YAML   push   store the code           deploy  run the job, build tables,
 run tests locally  ────►  check it automatically   ─────►  show the dashboard
                           ask for approval (PROD)
```

Think of it as a restaurant:

| Place | Role in the restaurant |
|---|---|
| Laptop | The test kitchen, where you try a new recipe |
| GitHub | The head chef, who checks the recipe before it reaches customers |
| Databricks | The real kitchen, where the food is cooked and served |

## 2. DEV and PROD

Two Databricks Free Edition workspaces, one for each environment (a free metastore holds at
most 500 objects, too few for both):

| | **DEV** (practice) | **PROD** (real) |
|---|---|---|
| Git trigger | a pull request into `main` | a merge into `main` |
| Workspace and secrets | DEV workspace, `DEV_DATABRICKS_*`, scope `neon-dev` | PROD workspace, `DATABRICKS_*`, scope `neon-prod` |
| Data goes to catalog | `dev` | `prod` |
| Bronze data | a frozen copy of PROD bronze, shared by Delta Sharing (`prod_bronze` to `prod_share`) | read from Neon every day |
| Code lives in folder | `/Workspace/databricks-platform/dev/sales` | `/Workspace/databricks-platform/prod/sales` |
| Deploy | automatic when CI passes on a pull request | only after **you click Approve** |
| Daily schedule | paused | one orchestrator job `retail_daily` every day 05:45 UTC runs the project jobs in data order (core, sales, store_ops / inventory, crm / scm, merchandising, finance, retail_overview, governance); the project schedules are paused; forecasting weekly, Monday 08:00 |

DEV is where mistakes are allowed. PROD is what people trust.

## 3. How one change travels

Example: you change the formula for **net sales**.

1. **On your laptop**, edit the SQL or the metric-view YAML, run `pytest`, and push a
   feature branch.
2. **Open a pull request into `main`.** GitHub runs **CI** automatically:
   * **lint**: is the code tidy?
   * **unit tests**: are the KPI formulas correct?
   * **bundle validate**: will Databricks accept the configuration?

   If anything is red, you cannot merge.
3. **When CI is green, DEV is deployed from the pull request.** It uploads the code to the
   DEV folder, runs the job on the frozen copy of PROD bronze, and checks that every
   dashboard chart still works. Every new push to the pull request deploys again.
4. **Merge the pull request into `main`.** **Deploy PROD** waits until you approve it in
   GitHub, then does the same steps for PROD.
5. **Each PROD deploy gets a tag**, `release/sales/<time>`. That is your save point for
   rollback.

## 4. What happens inside Databricks

Every data project job (`sales_daily`, `inventory_daily`, `finance_daily`, `scm_daily`, ...) runs the same steps;
data quality runs beside the metric views:

```text
Neon       ─JDBC─▶ BRONZE → SILVER → DQ GATE → GOLD → METRIC VIEWS → QUALITY CHECKS
                                 (silver rules)   └──▶ DATA QUALITY (gold rules)
                                              │
                                              ▼
                                          DASHBOARD
```

| Step | What it is | In restaurant terms |
|---|---|---|
| **Ingest (bronze)** | copies the shop's till database (Neon) into bronze over JDBC: only new or changed rows, logged in `ops` | the delivery truck arrives, and the delivery note is filed |
| **Silver** | cleaned data; bad rows go to the one `ops.quarantine` table (not one per table: the free metastore allows 500 objects) | washed and cut; rotten pieces set aside |
| **Gold** | totals per store per day and month | cooked dishes |
| **Metric views** | every KPI formula, written once (net sales, SSSG, ATV, UPT, YoY, …) | the official recipe book |
| **Data quality (DQX)** | measures rules on bronze, silver and gold; results on the Platform Ops dashboard | the hygiene inspector's report |
| **Quality checks** | automatic tests on the results (for example metric views against the Python reference) | taste test before serving |
| **Dashboard** | one per project: *Sales & Store Performance*, *Inventory*, *Finance*, *Supply Chain*, *Merchandising & Pricing*, *Store Operations* (same layout, see the [dashboard guide](dashboards.md)); *Platform Ops* shows ingestion and data quality | the plate the customer sees |

* **Why metric views?** A KPI such as *conversion rate* is defined in one place only. The
  dashboard, SQL and Genie all use that same formula, so the numbers always agree.
* **Why SQL plus a Python wrapper?** You write only `SELECT` statements and list them in
  `src/tables/tables.yml`. The shared Python code (`shared/python/platform_common`) does
  the rest: create, merge, quarantine and check. Adding a table needs no new Python.

## 5. What a bundle is

A **Databricks Asset Bundle** is a folder that describes *everything one project needs* in
Databricks, written as files in Git:

```text
projects/sales/                 ← one bundle
├── databricks.yml              ← the "main settings" file
├── resources/                  ← what to create in Databricks
│   ├── __init__.py             │   the daily job: one call to the shared factory
│   └── dashboard.yml           │   the dashboard
├── src/                        ← the code the job runs (SQL, YAML, Python)
└── dashboards/                 ← dashboard template
```

Instead of clicking around the Databricks UI, you describe the job and dashboard in files
(YAML, and Python for the job).
The Databricks CLI then reads these files and makes the workspace match them. Because it
is all in Git, every change is reviewed, versioned and can be rolled back.

Each project (`sales`, `inventory`, `finance`, …) is its **own bundle**, so it deploys on
its own without touching the others.

## 6. `databricks.yml`, section by section

[`projects/sales/databricks.yml`](../projects/sales/databricks.yml) has these parts.

### `bundle`: the name

```yaml
bundle:
  name: sales
```

The project's name. It is used in folder paths (`${bundle.name}`) and to keep this
project's deployment separate from the others.

### `include`: the other files to read

```yaml
include:
  - resources/*.yml
```

The settings are split over several files to keep them short. This line tells the CLI to
read every YAML file in `resources/` as part of this bundle.

### `python`: resources written in Python

```yaml
python:
  venv_path: ../../.venv                 # the repository's Python environment
  resources:
    - "resources:load_resources"         # resources/__init__.py, function load_resources
```

The daily job is not written in YAML: the CLI runs `resources/__init__.py`, which calls
the shared factory `platform_common.bundle.daily_job_resources()`. Every project gets the
same tasks, environments and parameters; the project only sets its name, description and
schedule. The `.venv` must have `databricks-bundles` (in `requirements-dev.txt`).

### `sync`: which files to upload

```yaml
sync:
  paths:
    - .                      # this project
    - ../../shared/python    # the shared Python package
  exclude:
    - tests/**               # tests stay in Git, not in Databricks
```

On deploy, the CLI uploads these files to the workspace. Because `shared/python` sits
outside the project folder, the upload keeps the repository layout:

```text
<deploy folder>/files/projects/sales/...
<deploy folder>/files/shared/python/...
```

The job's `entrypoint.py` relies on this layout to find the project code and the shared
code.

### `variables`: values that change per environment

```yaml
variables:
  catalog:                 # no default: each target must set it
  bronze_schema: {default: bronze}
  silver_schema: {default: silver}
  gold_schema:   {default: gold}
  warehouse_id:
    lookup:
      warehouse: Serverless Starter Warehouse   # name → ID, looked up at deploy time
  semantic_schema: {default: semantic}          # metric views: what users and dashboards read
  ops_schema:    {default: ops}                 # ingestion run log, watermarks
  neon_secret_scope:                            # neon-dev / neon-prod (read-only login)
  bronze_snapshot_from: {default: ""}           # dev: prod_share (frozen clone of PROD bronze)
  name_prefix:   {default: ""}                  # dev: "[dev] "
```

Variables are like blanks in a form. Resource files use them as `${var.catalog}`, and the
CLI fills them in at deploy time. So the **same** job definition writes to `dev.gold...`
in DEV and to `prod.gold...` in PROD.

`warehouse_id` is a *lookup*. You give the warehouse's name, and the CLI finds its ID, so
no workspace-specific ID is stored in Git.

### `targets`: one block per environment

A target is one place you can deploy to. The command `-t dev` or `-t prod` picks it.

```yaml
targets:
  dev:
    default: true                                          # used when no -t is given
    workspace:
      root_path: /Workspace/databricks-platform/dev/${bundle.name}
    permissions:
      - {level: CAN_MANAGE, group_name: users}             # everyone can work in DEV
    presets:
      trigger_pause_status: PAUSED                         # DEV schedule does not run
      tags: {project: sales, environment: dev}
    variables:
      catalog: dev                                         # fills in ${var.catalog}
      name_prefix: "[dev] "                                # "[dev] sales_daily"

  prod:
    mode: production                                       # extra safety checks
    workspace:
      root_path: /Workspace/databricks-platform/prod/${bundle.name}
    presets:
      tags: {project: sales, environment: prod}            # PROD names have no prefix;
                                                           # filter on this tag instead
    variables:
      catalog: prod
    run_as:
      user_name: ${workspace.current_user.userName}        # who the job runs as
    permissions:
      - {level: CAN_MANAGE, user_name: ${workspace.current_user.userName}}
      - {level: CAN_VIEW, group_name: users}               # others can only look
```

| Setting | Meaning |
|---|---|
| `root_path` | The workspace folder for this deployment. Without it, the CLI would use your personal home folder. |
| `permissions` | Who may change or view the job, dashboard and folder. |
| `presets` | Settings applied to every resource: pause the schedule, add tags. |
| `variables` | The values for this environment. They override the defaults above. |
| `mode: production` | Turns on extra safety checks before deploying, for example a warning when the deploy folder is a personal one. |
| `run_as` | The identity the PROD job runs as. Today it is the deploying user; later it should be a service principal. |

**How a value is chosen:** the target's value wins over the default. For example,
`${var.catalog}` becomes `dev` with `-t dev` and `prod` with `-t prod`.

## 7. The resource files

These are the **artefacts** the bundle creates in Databricks.

### `resources/__init__.py`: the daily job

```python
load_resources = daily_job_resources(
    "sales",  # job sales_daily ("[dev] sales_daily" in dev)
    description="Ingests the Neon POS database into bronze ...",
    cron="0 0 6 * * ?",  # standalone time (PAUSED: PROD runs through retail_daily)
)
```

The factory ([`shared/python/platform_common/bundle.py`](../shared/python/platform_common/bundle.py))
builds the same job for every project:

```text
ingest_neon → build_silver → dq_silver (gate) → build_gold → data_quality
                                                           → publish_metric_views → quality_checks
```

* Every task runs **the same Python file**, `src/jobs/entrypoint.py`. The first parameter
  says which step to do (`ingest`, `build-tables`, `data-quality`, `publish-metric-views`,
  `quality-checks`).
* `depends_on` chains the tasks, so they run in order and the job stops at the first
  failure.
* `--files-root=${workspace.file_path}` tells the task where the uploaded code lives.
* In PROD the job emails the deploying user on failure; one job run at a time.
* To see the job exactly as Databricks gets it: `databricks bundle validate -t dev -o json`.

### `resources/dashboard.yml`: the dashboard

```yaml
dashboards:
  sales_overview:
    display_name: "${var.name_prefix}Sales & Store Performance"
    file_path: ../.build/dashboards/sales_overview.lvdash.json
    warehouse_id: ${var.warehouse_id}
    dataset_catalog: ${var.catalog}
    dataset_schema: ${var.semantic_schema}
    embed_credentials: false
```

* The dashboard design is a JSON file. The committed template,
  `dashboards/sales_overview.lvdash.json` (generated from `sales_overview.spec.yml`), contains placeholders like
  `__CATALOG__.__SEMANTIC_SCHEMA__.sales_store_metrics`.
* Before each deploy, `scripts/bundle.sh` fills them in (`dev.semantic...` or `prod.semantic...`)
  and writes the result to `.build/`, which is not committed. The bundle deploys that
  filled-in copy.
* The placeholders are needed because metric-view datasets require full names, and bundle
  variables cannot reach inside the JSON file.

### How the dashboard is built

| Page | What it shows |
|---|---|
| **Sales** | KPI cards, net sales and SSSG trends, net sales by region, growth heatmap (store × category), biggest movers, category mix, store sales scorecard |
| **Store performance** | KPI cards, traffic and conversion trends, footfall vs conversion, store rankings, store performance scorecard |
| **About** | Data freshness and status, how to read the dashboard, KPI definitions, lineage, owner |
| **Filters** | Month, region, store, store type; they apply to every page |

Design rules that are easy to break when editing:

* **KPI card = CY, LY and change %.** The change is coloured by direction; for return rate and
  discount rate, where lower is better, the colours are inverted.
* **The month filter defaults to the last 3 complete months** (`now-3M/M` to `now-1M/M`). A
  period without last-year data inflates growth (history starts Jan 2025), so the default
  always has LY.
* **Trend charts ignore the month filter.** They read `store_trend`, a second dataset on the
  same metric view that the month filter is not bound to, so they always show every month.
* **Scorecards and movers use small SQL datasets over the metric views.** Lakeview tables
  cannot restyle NULL and charts cannot colour by sign, so these datasets format YoY as text
  (`+6.6 %`, `+0.3 pts`, `—` when there is no LY) or add a `direction` column. Because they
  aggregate per store or category, the month and store-type filters reach them through
  dataset parameters (`:period`, `:store_type`, `:region`, `:store`). No KPI formula lives
  here; they only call `MEASURE()` on the metric views.
* **Freshness** comes from `information_schema.tables.last_altered` of the gold tables, using
  bare names so each target reads its own catalog.
* **`scripts/verify_dashboards.py`** runs every widget query after each deploy, binding
  parameters to their widest values, so a broken chart fails the deploy.

### What the bundle does *not* create

| Object | Created by | Why |
|---|---|---|
| Catalogs `dev`, `prod` and their schemas | you, once: `scripts/bootstrap_uc.sql` (PROD), `scripts/setup_dev_workspace.sh` (DEV) | Several projects share them, so destroying one project must never delete them. |
| Tables (bronze, silver, gold) and ops tables (incl. `ops.quarantine`) | the job, every run | They are data, built from the source and the SQL files. |
| Secret scope `neon-prod` | you, once, with the CLI ([secrets.md](secrets.md)) | Secrets must never be in Git. |
| Governed tags, ABAC policies, access table | tags: you, once; the rest: the `governance` job | Policies are not a bundle resource type; access rows hold user emails. |
| Metric views | the job's `publish_metric_views` step | Metric views are not yet a bundle resource type. |

## 8. What else a bundle can deploy

The `sales` bundle uses `jobs`, `dashboards` and `genie_spaces`; `platform_ops` adds `alerts`.
The bundle schema of Databricks CLI 1.23.0 (`databricks bundle schema`) lists **39**. In
this CLI version, bundles are also called *Declarative Automation Bundles*.

### Resource types by purpose

✅ marks the types this repository already uses.

| Purpose | Resource keys | Example use |
|---|---|---|
| **Orchestration and ETL** | `jobs` ✅, `pipelines`, `job_runs` | Scheduled jobs; Lakeflow pipelines (streaming tables, materialized views) |
| **Unity Catalog** | `catalogs`, `schemas`, `volumes`, `external_locations` | Catalogs, schemas, file volumes, links to cloud storage |
| **BI and analytics** | `dashboards` ✅, `alerts` ✅, `genie_spaces` ✅, `sql_warehouses` | AI/BI dashboards, SQL alerts, Genie spaces for questions in plain language |
| **Data quality** | `quality_monitors` | Quality and drift monitoring on a table |
| **Machine learning** | `experiments`, `models`, `registered_models`, `features` | MLflow experiments, models registered in Unity Catalog, features |
| **Model serving and AI** | `model_serving_endpoints`, `model_services`, `model_provider_services`, `mcp_services` | Endpoints that serve a model or LLM; MCP services |
| **Vector search (RAG)** | `vector_search_endpoints`, `vector_search_indexes` | Vector indexes for document-based AI apps |
| **Apps** | `apps` | Databricks Apps (Streamlit, Dash, Flask, …) |
| **OLTP database (Lakebase / Postgres)** | `postgres_projects`, `postgres_branches`, `postgres_databases`, `postgres_endpoints`, `postgres_roles`, `postgres_catalogs`, `postgres_synced_tables`, `postgres_snapshot_schedules`, `database_instances`, `database_catalogs`, `synced_database_tables` | Managed Postgres databases and Delta-to-Postgres table sync |
| **Compute** | `clusters`, `cluster_policies`, `instance_pools` | Classic clusters and their policies |
| **Security** | `secret_scopes`, `secrets` | Storage for passwords and API keys |

**There is no `metric_views` type.** That is why the job's `publish_metric_views` task
creates the metric views.

### Other bundle features

| Feature | Command or setting |
|---|---|
| Upload code to the workspace | `sync` ✅ |
| Build a Python wheel or JAR and upload it | `artifacts` |
| Run a job or pipeline | `bundle run` ✅ |
| One definition for many environments | `targets` ✅ + `variables` ✅ |
| Set access rights and the job identity | `permissions` ✅, `run_as` ✅ |
| Turn something made in the UI into YAML | `bundle generate` ✅ (used by `capture-dashboard`) |
| Link an existing resource to the bundle | `bundle deployment bind` |
| Delete everything the bundle created | `bundle destroy` ✅ |

### What works on Free Edition

The list above is what bundles support. Free Edition allows less:

| Status | Resource types | Reason |
|---|---|---|
| ❌ Not available | `clusters`, `instance_pools`, extra `sql_warehouses` | Serverless compute only, and exactly one SQL warehouse |
| ⚠️ Needs admin rights | `catalogs`, `external_locations`, `cluster_policies` | Usually requires metastore or workspace admin privileges |
| ⚠️ Limited by quota, test first | `model_serving_endpoints`, `vector_search_*`, `apps`, Lakebase / `postgres_*` | Free Edition has small fair-use limits |
| ✅ Usable for next steps | `pipelines` (one active per type), `schemas`, `alerts`, `genie_spaces`, `quality_monitors`, `experiments`, `registered_models` | Within Free Edition limits |

Both former ideas are now in use: `platform_ops` has SQL **`alerts`** on the ops tables,
and `sales` has a **`genie_spaces`** resource (*Sales Assistant*) so users can ask the
metric views questions in plain language.

The full reference for every type is in the Databricks docs:
<https://docs.databricks.com/dev-tools/bundles/resources.html>.

## 9. What `bundle deploy` actually does

When you run `bash scripts/bundle.sh sales dev deploy`:

```text
1. render      fill in the dashboard template          → .build/dashboards/*.json
2. read        databricks.yml + resources/*.yml + resources/__init__.py, pick target "dev", fill in ${...}
3. upload      sync.paths files                         → <root_path>/files/
4. compare     what is in Git  vs  what was deployed last time (<root_path>/state/)
5. apply       create / update / delete the job and dashboard to match
6. save        write the new state                      → <root_path>/state/
```

After a DEV deploy, the workspace looks like this:

```text
/Workspace/databricks-platform/dev/sales/
├── files/       the uploaded code (projects/sales/..., shared/python/...)
└── state/       the bundle's record of what it deployed
```

The **state** is how the bundle remembers what it created. If you delete a dashboard from
`dashboard.yml`, the next deploy sees it in the state and removes it from Databricks. If a
change would delete or recreate something, the deploy **stops and asks** instead of doing
it silently.

## 10. Commands you will use

`scripts/bundle.sh <project> <dev|prod> <command>` wraps the Databricks CLI. GitHub
Actions uses the same script, so local and CI behave the same.

| Command | Plain meaning |
|---|---|
| `validate` | "Is my configuration correct?" Checks without changing anything. |
| `deploy` | "Make Databricks match my files." Uploads code and creates or updates resources. |
| `run` | "Start the job now and wait." |
| `verify` | "Does every dashboard chart still work?" Runs each widget's query. |
| `summary` | "What is deployed, and where?" Lists resources with links. |
| `capture-dashboard <key>` | "Save my UI edits." Copies a DEV dashboard edited in the UI back into the template. |
| `destroy` | "Remove this deployment." Refused for PROD unless you set a special flag. |

A typical DEV session:

```bash
bash scripts/bundle.sh sales dev validate
bash scripts/bundle.sh sales dev deploy
bash scripts/bundle.sh sales dev run
bash scripts/bundle.sh sales dev verify
```

## 11. Safety features

* **No passwords in the code.** Secrets live only in GitHub Secrets and a Databricks secret
  scope ([secrets.md](secrets.md)).
* **PROD needs a human approval** in GitHub.
* **PROD data is need-to-know.** Users see only their regions, and costs only if allowed
  (ABAC, see the [governance project](../projects/governance/README.md)).
* **PROD cannot be deployed from a laptop** by accident; `bundle.sh` refuses unless
  `ALLOW_LOCAL_PROD=1` is set.
* **Only changed projects deploy.** A change in `sales` does not redeploy `finance`.
* **Rollback:** run *Deploy PROD* again with an old `release/...` tag. It restores the
  code, job, dashboard and KPI formulas. Data is not rolled back; use Delta time travel
  (`RESTORE TABLE`) for that.
* **Portable.** All logic is in `scripts/`, so moving to GitLab only means rewriting the
  pipeline YAML.

## 12. Glossary

| Word | Meaning |
|---|---|
| **Bundle** | A project folder with `databricks.yml` that describes its Databricks resources. |
| **Target** | One place a bundle can be deployed to: here `dev` or `prod`. |
| **Resource** | Something the bundle creates in Databricks: a job or a dashboard. |
| **Variable** | A blank such as `${var.catalog}`, filled in per target. |
| **Catalog / schema** | Unity Catalog's folders for tables: `dev.gold.fct_sales_store_month`. |
| **Secret scope** | A Databricks store for passwords; jobs read it, logs show `[REDACTED]`. |
| **Watermark** | The newest change time already loaded; the next load reads only newer rows. |
| **Metric view** | A view that stores KPI formulas, queried with `MEASURE(...)`. |
| **State** | The bundle's record of what it deployed last time. |
| **CI** | Automatic checks on every pull request. |
| **Environment (GitHub)** | A GitHub setting that holds secrets and an approval rule for `dev` or `prod`. |
