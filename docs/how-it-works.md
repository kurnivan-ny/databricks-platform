# How it works

For: a new team member. A plain tour of the platform: where the code goes, what happens in
Databricks, and what the bundle files do. Read it in 15 minutes. Design decisions are in
[architecture.md](architecture.md); installation is in the [setup guide](setup.md).

1. [The big picture](#1-the-big-picture)
2. [DEV and PROD](#2-dev-and-prod)
3. [How one change travels](#3-how-one-change-travels)
4. [What happens inside Databricks](#4-what-happens-inside-databricks)
5. [What a bundle is](#5-what-a-bundle-is)
6. [`databricks.yml`, section by section](#6-databricksyml-section-by-section)
7. [The resource files](#7-the-resource-files)
8. [What `bundle deploy` does](#8-what-bundle-deploy-does)
9. [Commands you will use](#9-commands-you-will-use)
10. [Safety features](#10-safety-features)
11. [Glossary](#11-glossary)

## 1. The big picture

There are three places, and your code moves through them in order:

![How one change travels](diagrams/change-path.svg)

*Code moves from your laptop to GitHub, then is deployed to Databricks.*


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
| Daily schedule | paused | job `retail_daily` at 05:45 UTC runs every project job in order ([orchestration](../projects/orchestration/README.md)); `forecasting_weekly` runs Mondays 08:00 UTC |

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

Every data project job (`sales_daily`, `inventory_daily`, ...) runs the same steps:

![Project job task flow](diagrams/project-job-flow.svg)

*The tasks of every project job, in order.*

| Step | What it is |
|---|---|
| **Ingest (bronze)** | copies the Neon tables over JDBC: only new or changed rows, every load logged in `ops` |
| **Silver** | cleaned and typed; bad rows go to the one `ops.quarantine` table (one per catalog: the free metastore allows 500 objects) |
| **DQ gate** | DQX rules on bronze and silver; a failing enforced rule stops the job before gold |
| **Gold** | facts and dimensions: additive measures per store, product, day or month |
| **Metric views** | every KPI formula, written once (net sales, SSSG, ATV, YoY, ...) |
| **Data quality (DQX)** | rules on gold; results on the Platform Ops dashboard |
| **Quality checks** | tests on the results, e.g. metric views against the Python reference, gold against silver |
| **Dashboard** | one per business project, same layout ([dashboard guide](dashboards.md)) |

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

The bundles in this repository deploy four resource types: **jobs**, **dashboards**, **SQL alerts**
(`platform_ops`, `retail_overview`) and one **Genie space** (`sales`). Free Edition has serverless
compute and one SQL warehouse only, so there are no clusters or extra warehouses. The full list of
resource types is in the
[Databricks docs](https://docs.databricks.com/dev-tools/bundles/resources.html).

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

The same tasks as in [section 4](#4-what-happens-inside-databricks):

![Project job task flow](diagrams/project-job-flow.svg)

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

The dashboard design, its filters and how to change it: [dashboard guide](dashboards.md).

### What the bundle does *not* create

| Object | Created by | Why |
|---|---|---|
| Catalogs `dev`, `prod` and their schemas | you, once: `scripts/bootstrap_uc.sql` (PROD), `scripts/setup_dev_workspace.sh` (DEV) | Several projects share them, so destroying one project must never delete them. |
| Tables (bronze, silver, gold) and ops tables (incl. `ops.quarantine`) | the job, every run | They are data, built from the source and the SQL files. |
| Secret scope `neon-prod` | you, once, with the CLI ([secrets.md](secrets.md)) | Secrets must never be in Git. |
| Governed tags, ABAC policies, access table | tags: you, once; the rest: the `governance` job | Policies are not a bundle resource type; access rows hold user emails. |
| Metric views | the job's `publish_metric_views` step | Metric views are not yet a bundle resource type. |

## 8. What `bundle deploy` does

When you run `bash scripts/bundle.sh sales dev deploy`:

![What bundle deploy does](diagrams/bundle-deploy-steps.svg)

*The six steps of `bundle deploy`.*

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

## 9. Commands you will use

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

## 10. Safety features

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

## 11. Glossary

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
