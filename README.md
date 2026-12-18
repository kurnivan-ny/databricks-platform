# Databricks CI/CD platform

A local-first CI/CD platform built on **Databricks Free Edition**, **Databricks
Asset Bundles** and **GitHub Actions**.

* Every project under `projects/` is an independent bundle, deployed separately: `core` (shared dimensions), nine
  business projects (`sales`, `inventory`, `finance`, `scm`, `merchandising`, `store_ops`, `crm`, `forecasting`, `retail_overview`, one dashboard each), `governance`
  (access control), `platform_ops` (monitoring) and `orchestration` (the daily PROD batch job `retail_daily`, 05:45 UTC).
* DEV and PROD run in two Databricks Free Edition workspaces (catalogs `dev` and `prod`; the
  500-object limit of one metastore does not fit both). DEV bronze is a frozen copy of PROD
  bronze through Delta Sharing (`prod_bronze` to `prod_share`). See the [runbook](docs/runbook.md#dev-workspace).
* Business users can ask the sales metric views questions in plain language (Genie space).
* PROD data is protected by attribute-based access control (governed tags, row filter, column
  mask) driven by an access table.
* A pull request deploys its changed projects to DEV (on a frozen copy of PROD bronze)
  once CI passes. Merging to `main` deploys to PROD after a manual approval.
* Job failures and SQL alerts (stale tables, failing quality rules, unusual volume) email the
  deploying user; a weekly workflow warns before tokens expire; old ops rows are trimmed
  weekly.

![Platform architecture](docs/diagrams/architecture.svg)

*Code moves from a laptop to GitHub. GitHub Actions deploys and runs each bundle in the
Databricks workspace (DEV or PROD) using that workspace's personal access token held in GitHub
Secrets. All source data comes from a simulated retail database in Neon PostgreSQL (history
from 2025-01-01), ingested over JDBC.*

## Documentation

New here? Read **[How it works](docs/how-it-works.md)** to understand the platform, then the
**[Setup guide](docs/setup.md)** to install it.

| Document | Read it for |
|---|---|
| [Setup guide](docs/setup.md) | **Start here to install:** laptop, Databricks, Neon, secret scope, GitHub secrets and environments, first run |
| [How it works](docs/how-it-works.md) | Beginner guide: the big picture, DEV vs PROD, what each bundle file does, every resource type a bundle can deploy |
| [Architecture](docs/architecture.md) | Design decisions, Free Edition constraints, workspace layout, limitations |
| [Runbook](docs/runbook.md) | Local setup, deploy/run/verify, rollback, Neon source, ingestion, data quality, troubleshooting |
| [Secrets](docs/secrets.md) | Every credential: where it lives, how to check and rotate it, what to do if one leaks |
| [Dashboard guide](docs/dashboards.md) | How to read the business dashboards (cards, filters, access) and how to change them |
| [Target architecture](docs/target-architecture.md) | **Next:** all retail domains in one connected loop, the refactor, spike results, roadmap |
| [Data contracts](docs/data-contracts.md) | Planned source tables per domain, the daily simulation loop, gold facts, job DAG, ABAC tags |
| [KPI catalog](docs/kpi-catalog.md) | Every KPI with definition, formula, direction and target; generated from `catalog/kpis.yml` |
| [Retail Overview project](projects/retail_overview/README.md) | Cross-domain dashboard: store health score, alerts, recommendations, P&L incl. online |
| [KPI definitions](docs/kpi-definitions.md) | Formulas for net sales, SSSG, gross margin, sales/m², traffic, conversion, ATV, UPT, ASP, … |
| [Core project](projects/core/README.md) | Shared dimensions: store, product, brand, supplier, DC, transporter, date |
| [Sales project](projects/sales/README.md) | What the `sales` bundle contains |
| [Finance project](projects/finance/README.md) | Store P&L: net sales vs budget, margins, operating expenses and profit |
| [Merchandising project](projects/merchandising/README.md) | Promotion sales and uplift, markdowns, price changes, range breadth and GMROI from the Neon `merch` schema, the till and the stock |
| [CRM project](projects/crm/README.md) | Members, loyalty points, campaigns and customer service: the Customer & Loyalty dashboard |
| [Inventory project](projects/inventory/README.md) | Stock on hand, days of cover, stockouts and turnover from the Neon back-office stock movements |
| [SCM project](projects/scm/README.md) | Supply chain: inbound, outbound and transport, online fulfilment, DC labour and DC stock |
| [Store Operations project](projects/store_ops/README.md) | Store labour, attendance, headcount and the P&L staff cost from the Neon `hr` schema |
| [Forecasting project](projects/forecasting/README.md) | Weekly demand forecast per store (MLflow, Unity Catalog model) and its accuracy |
| [Governance project](projects/governance/README.md) | ABAC on `prod`: region and store row filters, cost mask, access table |
| [Orchestration project](projects/orchestration/README.md) | The daily PROD batch: job `retail_daily` runs every project job in dependency order |
| [Platform Ops project](projects/platform_ops/README.md) | The Platform Ops dashboard (ingestion, data quality, access & usage), SQL alerts, retention |

## Repository layout

```text
.github/workflows/    ci.yml · deploy-dev.yml · deploy-prod.yml · _deploy.yml (reusable) · oltp-simulator.yml · token-expiry.yml
projects/<project>/   one Databricks Asset Bundle per project (databricks.yml)
  resources/          __init__.py: the daily job (shared Python factory) · dashboard.yml
  src/ingestion/      sources.yml: JDBC source tables and their load types
  src/quality/        dq_checks.yml: DQX data-quality rules
  src/tables/         tables.yml registry + SQL SELECT files
  src/metric_views/   Unity Catalog metric views (KPI formulas)
  src/<package>/      project Python (KPI reference, checks)
  src/jobs/           entrypoint.py: finds the code, runs platform_common.job_entrypoint
                      (+ the project's own commands)
  dashboards/         dashboard specs (*.spec.yml) and the generated AI/BI templates
  tests/              the project's own business tests (platform rules: shared/tests)
simulator/            the Neon OLTP simulator (migrations in simulator/sql)
shared/python/        platform_common: job factory (bundle.py), job entrypoint, JDBC ingestion +
                      ops log, table builder, metric views, DQX, governance, retention, checks,
                      dashboard library
templates/project/    skeleton of a new project (scripts/new_project.sh <name>)
scripts/              CI-agnostic tooling (bundle.sh, build_dashboards.py, build_kpi_docs.py, changed_projects.py, ...)
catalog/kpis.yml     the one list of KPIs (docs/kpi-catalog.md is generated from it)
docs/                 documentation and SVG diagrams
```

## Quick start

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt    # macOS/Linux: .venv/bin/python
.venv/Scripts/python -m pytest                                  # unit tests, no workspace needed

export DATABRICKS_CONFIG_PROFILE=free-edition                   # first time: docs/setup.md
bash scripts/bundle.sh sales dev validate
bash scripts/bundle.sh sales dev deploy
bash scripts/bundle.sh sales dev run
bash scripts/bundle.sh sales dev verify
```

PROD is deployed by GitHub Actions only.
