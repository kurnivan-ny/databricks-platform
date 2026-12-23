# Production on a paid Databricks account

What changes when the platform moves from Free Edition to a paid Databricks account. The code stays the
same; configuration, identity and a few services change. Items marked *(plan-dependent)* depend on the
cloud (AWS, Azure, GCP) or the plan tier (Premium, Enterprise); check them against your contract. No
prices are given here.

![Target layout on a paid account](diagrams/production-paid.svg)

*Target layout: one metastore, one workspace per environment, service principals instead of tokens.*

## Free Edition compared with a paid account

| Area | Free Edition | Paid account |
|---|---|---|
| Workspaces and metastore | two accounts, two metastores (500-object limit each) | one Unity Catalog metastore per region, shared by dev, optional staging and prod workspaces. Bind catalog `prod` read-write to the prod workspace and read-only to the dev workspace, and `dev` to the dev workspace (workspace-catalog binding) |
| DEV data | Delta Sharing `prod_bronze` to `prod_share`, then a deep clone | a plain `SELECT` grant on `prod.bronze` to the dev group, or a (shallow or deep) clone job. Delta Sharing only for external partners |
| Identity and CI/CD | personal access tokens in GitHub secrets | service principals with OAuth, one per environment; GitHub Actions authenticates by workload identity federation (OIDC), no PATs. Bundle `run_as` is the service principal. Keep the approval rule on the `prod` GitHub environment |
| Compute | serverless only, daily fair-use quota | serverless jobs and SQL warehouses with budgets and tags, or job clusters under cluster policies *(plan-dependent)*. One SQL warehouse per audience (dashboards, analysts, CI) sized on its own |
| Cost tracking | `system.billing.usage` priced with `list_prices` (Platform Usage & Governance) | the same, with account prices or `system.billing.cost` where the account provides it *(plan-dependent)* |
| Limits | 500 objects per metastore, daily compute limit | no object quota to plan around; plan naming and retention instead. One `ops.quarantine` per catalog stays unless per-table quarantine tables are preferred |
| Source ingestion | JDBC pull from Neon with watermarks; a simulator writes the source | real POS and ERP sources. Lakeflow Connect (managed Postgres CDC) or Lakeflow Declarative Pipelines with Auto Loader or CDC *(connector availability is cloud and plan dependent)*. Secrets in a Databricks secret scope backed by the cloud key vault |
| Orchestration | job `retail_daily`: a `run_job_task` chain | the same chain, plus file-arrival or table-update triggers, retries, SLA alerts and notifications to on-call (email, Slack, PagerDuty) |
| Governance | ABAC policies on governed tags; hand-kept `governance.user_access` table | the same ABAC. Groups come from the identity provider by SCIM (Entra ID, Okta) and the filters read group membership instead of a table. Audit with `system.access.audit`; add data classification and lineage reviews |
| Reliability and DR | Delta time travel, `RESTORE` | the same, plus predictive optimization for `OPTIMIZE` and `VACUUM`, deep clone to another region for DR, and promotion dev, staging, prod *(DR options are cloud dependent)* |
| BI | Lakeview dashboards, one Genie space, SQL alerts; the daily flash report is a manual subscription | the same, plus scheduled dashboard subscriptions for the flash report, Databricks Apps or embedded dashboards |

## What does not change

Bundles and the project layout, `tables.yml`, the SQL files, metric views, the KPI catalog, dashboard specs,
DQX rules and tests. 

## Where this repository would change

| File | Change |
|---|---|
| `projects/*/databricks.yml` | `targets` (add `staging`), `variables` (catalog names, `neon_secret_scope`, `bronze_snapshot_from` left empty), `run_as` to a service principal, `permissions` to groups |
| `scripts/bundle.sh` | the per-target CLI profiles (`dev`, `free-edition`) become OAuth or service-principal profiles |
| `.github/workflows/_deploy.yml` (and `ci.yml`, `token-expiry.yml`) | replace the `DEV_DATABRICKS_*` and `DATABRICKS_*` token secrets with OIDC login; the token-expiry workflow is no longer needed |
| `scripts/bootstrap_uc.sql`, `scripts/setup_dev_workspace.sh` | one metastore: catalogs, schemas and bindings created once; the Delta Sharing steps disappear |
| `projects/*/src/ingestion/sources.yml` | point at the real sources, or replace the JDBC ingestion by Lakeflow Connect |
| `projects/governance` | policy functions read IdP group membership instead of `user_access` |
| `projects/orchestration/resources/retail_daily.yml` | triggers, retries, notifications |

See also [architecture](architecture.md) for the Free Edition design and [secrets](secrets.md) for the current
credentials.
