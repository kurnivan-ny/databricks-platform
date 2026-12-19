# Architecture

For: anyone who needs to know *why* the platform is built this way. It covers the goals, the Free
Edition limits, the two environments, the data design, CI/CD, security and the known limitations.
The step-by-step tour is in [how it works](how-it-works.md).

1. [Goals](#goals)
2. [Free Edition constraints](#free-edition-constraints)
3. [Environments and workspace layout](#environments-and-workspace-layout)
4. [Domains and layers](#domains-and-layers)
5. [Data and transformation design](#data-and-transformation-design)
6. [CI/CD design](#cicd-design)
7. [Security](#security)
8. [Limitations](#limitations)

Leaving Free Edition: [production on a paid account](production-paid-databricks.md).

## Goals

* Build a local-first CI/CD on **Databricks Free Edition** and **GitHub Actions**.
* Deploy each project as its own Databricks Asset Bundle, and deploy only projects that
  changed.
* Separate DEV and PROD in two Free Edition workspaces (one metastore each: a metastore
  holds at most 500 objects), one catalog per workspace (`dev`, `prod`).
* Deploy to DEV automatically; deploy to PROD after manual approval.
* Allow rollback per project.
* Keep all logic in scripts, so moving to GitLab CI only means rewriting the pipeline YAML.

![Platform architecture](diagrams/architecture.svg)

*Laptop, GitHub, Databricks. Actions deploys and runs bundles; the `prod` environment gates PROD.
Credentials are listed in [secrets.md](secrets.md).*

## Free Edition constraints

| Constraint (Databricks docs, Nov 2026) | Design response |
|---|---|
| Serverless compute only | Job tasks use serverless environments (`environment_version: "4"`) |
| One SQL warehouse, 2X-Small | Dashboards look up *Serverless Starter Warehouse* by name |
| 5 concurrent job tasks per account | Tasks run in sequence; CI deploys one project at a time |
| One active pipeline per type | Not relevant: no Lakeflow pipeline, only plain Delta tables |
| No account console or account APIs | No service principals or GitHub OIDC, so CI uses **personal access tokens** |
| Daily fair-use compute quota | Small synthetic dataset; ingestion reads only new or changed rows; DEV runs are paced, DEV bronze is a frozen copy |
| 500 objects per metastore (tables, views, metric views) | One workspace and metastore per environment; one `ops.quarantine` per catalog instead of one per silver table; few new tables per feature (the *Storage & optimization* page of Platform Usage & Governance shows the count) |
| Not for commercial use | Synthetic data only |

On the GitHub **free plan**, environment secrets and required reviewers work only in
**public** repositories, so the repository is public. Secrets never appear in the code.

## Environments and workspace layout

| | DEV | PROD |
|---|---|---|
| Git trigger | pull request into `main` (CI green) | merge into `main` |
| Workflow | `ci.yml` job *Deploy DEV*, automatic (`deploy-dev.yml` by hand) | `deploy-prod.yml`, after approval |
| Bronze data | frozen `DEEP CLONE` of PROD bronze via Delta Sharing, refreshed on request (sources PROD lacks: read from Neon) | ingested from Neon |
| Bundle target | `dev` (job schedule paused) | `prod` (`mode: production`; the batch runs from the orchestrator job `retail_daily`) |
| Catalog | `dev` | `prod` |
| Workspace | its own Free Edition workspace (own metastore) | the original Free Edition workspace |
| Schemas | `bronze`, `silver`, `gold`, `semantic`, `ops`, `governance` | same |
| Workspace folder | `/Workspace/databricks-platform/dev/<project>` | `/Workspace/databricks-platform/prod/<project>` |
| Folder, job and dashboard permissions | all users: manage | deployer: manage · all users: view |
| Token and host | repo secrets `DEV_DATABRICKS_HOST`, `DEV_DATABRICKS_TOKEN` | `DATABRICKS_HOST` repo secret, `prod` environment secret `DATABRICKS_TOKEN` |
| Neon source | only for tables PROD lacks: branch `main`, read-only login, scope `neon-dev` | branch `main`, read-only login, scope `neon-prod` |

```text
/Workspace/databricks-platform/
├── dev/<project>/     files, state and resources deployed from the latest pull request
└── prod/<project>/    files, state and resources deployed from main
```

* **Both workspaces use the same folder layout.** That makes the deployed code easy
  to find. The paths are set explicitly in `databricks.yml`; without them the CLI would
  deploy into the deploying user's home folder.
* **`Shared` is not used for code.** Every user can edit `Shared`, and Databricks advises against it
  for production deployments. The only use is the MLflow experiment folder of `forecasting`.
* **Schemas are created once by `scripts/bootstrap_uc.sql`, not by bundles.** Destroying
  one project can therefore never drop a schema another project uses.

## Domains and layers

![Domain map](diagrams/domain-map.svg)

One Neon schema, one bundle and its own metric views per domain. A domain reads another domain only
through its **gold** `dim_*` and `fct_*` tables, never its silver or bronze, and runs after the domains it
reads ([order](../projects/orchestration/README.md)). Tables of each domain: [data contracts](data-contracts.md).

![Layers](diagrams/target-layers.svg)

| Domain | Owns |
|---|---|
| `core` | shared dimensions: store, product, brand, supplier, DC, transporter, date |
| `sales` | store and online sales, traffic, returns, baskets, payments, gift cards |
| `inventory` | stock (stores and DCs), shrink, scrap, near expiry, lost sales |
| `scm` | purchase orders, DC inbound and outbound, transport, online fulfilment, DC labour |
| `merchandising` | prices, promotions, markdowns, assortment, rafaksi, vendor terms |
| `store_ops` | store staff, shifts, attendance, audits, safety, cash counts |
| `crm` | members, loyalty, campaigns, customer service, NPS |
| `finance` | store and company P&L, budget, capex, working capital |
| `forecasting` | weekly demand forecast and its accuracy |
| `retail_overview` | cross-domain health score, alerts, recommendations, company P&L incl. online |

A small domain is merged into a bigger one when they share data and owner (loss prevention is in
`inventory`, customer service in `crm`, online orders in `sales` with `channel = 'ONLINE'`).

## Data and transformation design

![Sales data flow](diagrams/sales-data-flow.svg)

*Each arrow is one job task step. Ingestion copies the Neon POS tables into bronze over JDBC
(incremental by watermark) and logs every load in `ops`; silver merges on keys and
quarantines rejected rows (one `ops.quarantine` table, because of the 500-object limit), gold aggregates, the metric views hold every KPI formula, and DQX
measures bronze, silver and gold into `ops` (critical silver rules gate gold).*

| Decision | Why |
|---|---|
| **SQL holds the logic; a config-driven Python wrapper runs it.** Each table is one `SELECT` file plus an entry in `src/tables/tables.yml`. | Adding a table needs no Python. The wrapper (`shared/python/platform_common/tables.py`) is shared by all projects. |
| **Plain managed Delta tables.** No streaming tables, no Lakeflow pipeline, no materialized views. | The data is small and full gold rebuilds are cheap. This also avoids the one-active-pipeline limit. |
| **Bronze from Neon over JDBC**, config-driven (`sources.yml`): load types `append` / `update` / `overwrite`, timestamp watermarks, audit columns, run log in `ops`. | Incremental and re-runnable; every load is traceable to a run; schema drift is recorded, not silent. |
| **Data quality with DQX** (`dq_checks.yml`, results in `ops.dq_results`): report-only except rules marked `enforce`, which gate gold (silver rules run right after silver). | Every layer is measured without changing what loads; critical silver problems never reach gold or the dashboards. The silver expectations remain the one place that drops rows. |
| **Write modes:** silver `merge` (current state) and `scd2` (master data history), gold `replace`. | Silver upserts by business key; products and stores keep every version as plain Delta tables (no streaming); gold is always consistent. |
| **Expectations:** `expect` (warn), `expect_or_drop` (rows go to `ops.quarantine`, one table per catalog), `expect_or_fail` (stop the build). | Bad data is visible, not silent. |
| **Unity Catalog metric views are the semantic layer.** Gold tables hold only additive measures; every ratio, prior-year and YoY measure is defined once. | Ratios stay correct at any filter or grouping. The dashboard, SQL and Genie share one definition. |
| **Metric views, not materialized views.** | The duplication came from definitions written many times, not from slow queries. A materialized view is one more pipeline in the daily quota, and its stored rows bypass the row filter unless the policy is set on it again. |
| **The job publishes the metric views.** It runs `CREATE OR REPLACE VIEW … WITH METRICS`. | Metric views are not yet a bundle resource type. Redeploying an old release and re-running the job also rolls them back. |
| **The dashboard reads the metric views directly.** Templates use `__CATALOG__` tokens, rendered per target. | Metric-view datasets need fully qualified names, which bundle variables cannot reach inside the JSON file. |
| **ABAC with governed tags and catalog policies** (`projects/governance`). Tags are set from `tables.yml`; access lives in a table, not in Git. | One policy per rule covers every current and future tagged table; the repository is public, so user emails stay in the workspace. |
| **One batch job, `retail_daily` (05:45 UTC)** (`projects/orchestration`) runs every project job in data order with `run_job_task`; project schedules stay paused. The simulator skips ticks 05-08 UTC. | Dependencies between domains are explicit, no cron offsets, one place to repair a failed run. |
| **Cross-domain KPIs read gold only** (`projects/retail_overview`: health score, alerts, P&L incl. online). | A division never reads another division's silver or bronze. |
| **`catalog/kpis.yml` is the one list of KPIs**; `docs/kpi-catalog.md` is generated from it (`scripts/build_kpi_docs.py`). | One KPI name, one definition; a test fails when the page is stale. |
| **Platform Ops is its own bundle** (`projects/platform_ops`, dashboard only, no job), reading the shared `ops` schema by bare table name. | Operational monitoring for every project in one place; it deploys independently and needs no tokens. |

## CI/CD design

![CI/CD flow](diagrams/cicd-flow.svg)

*Top lane: a pull request deploys to DEV automatically once CI passes. Bottom lane: merging to
`main` waits for approval before deploying to PROD. Rollback goes through the same
approval.*

* **Change detection.**
  * A PR validates projects changed relative to its base branch.
  * A pull request deploys the projects it changes to DEV.
  * A PROD deploy compares each project with its tag `deploy/prod/<project>`, which moves
    only after success, so a failed or cancelled run never hides a change.
  * Changes under `shared/` affect every project: all are deployed to DEV, but only projects with own changes plus `core` and `sales` run their DEV job (manual CI run with `run_all` runs every job). PROD runs every changed project.
* **Each deploy is also the integration test.** It runs `bundle validate`, then
  `bundle deploy`, then the project job (data → tables → metric views → quality checks).
  Finally `verify_dashboards.py` runs every widget query of the deployed dashboard.
* **Rollback.**
  * Every PROD deploy creates an immutable tag, `release/<project>/<UTC timestamp>`.
  * Re-running *Deploy PROD* with that tag restores the code, job, dashboard and metric
    views.
  * Data is not rolled back; use Delta time travel if needed.
* **Portability.** The workflows only call scripts in `scripts/`. The GitLab mapping:

  | GitHub | GitLab |
  |---|---|
  | workflows | `.gitlab-ci.yml` |
  | environments | protected environments |
  | secrets | masked CI/CD variables |

## Security

* No hosts, tokens, passwords or workspace IDs are in the repository. A unit test fails if a
  token pattern is committed. Every credential is listed in [secrets.md](secrets.md).
* **ABAC on `prod`** ([governance](../projects/governance/README.md)): governed tags on
  columns, catalog-level row filters (region, store) and a column mask (costs), and an access table
  edited with SQL. Users not in the table see nothing; only `semantic` (metric views
  and status views) is granted to `account users`; the deploying identity is exempt.
* Databricks reads Neon with a read-only login (`lakehouse_ro`, created with SQL so it is
  not a `neon_superuser`); only the simulator holds the writer login.
* Pull requests from forks never receive secrets; bundle validation runs only for
  same-repository PRs.
* `bundle.sh` refuses a local `prod` deploy unless `ALLOW_LOCAL_PROD=1` is set, and refuses
  `destroy` on prod unless `ALLOW_PROD_DESTROY=1` is set.
* Deploys never auto-approve destructive changes; CI stops for a human instead.
* The Databricks CLI is pinned (`.databricks-cli-version`) and its download is checked
  against the release SHA-256 sums.

## Limitations

* **DEV does not test ingestion against Neon.** Its bronze is a frozen copy of PROD, so a
  change to the ingestion code first meets Neon in PROD (it is unit-tested before).
* **One person, two workspaces.** The DEV and PROD tokens belong to the same person but to
  different workspaces, so DEV CI cannot touch PROD data at all. On a paid workspace, use
  one service principal per environment (OAuth or GitHub OIDC).
* **Separate compute.** DEV and PROD each have their own warehouse and daily compute quota.
* **Shared source.** DEV bronze is a frozen `DEEP CLONE` of PROD bronze through Delta Sharing
  (catalog `prod_share`, a read-only view of `prod.bronze`). Only sources PROD does not have
  yet are read from Neon (scope `neon-dev`, same branch `main`; safe because the login is
  read-only).
* **Rollback restores code, not data.**
* **Dashboard UI edits are not saved automatically.** Capture them back into the template
  (see the runbook).
