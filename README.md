# Databricks retail lakehouse

A retail data platform built on **Databricks Free Edition**, **Databricks Asset Bundles** and
**GitHub Actions**. A simulated retail business writes to Neon PostgreSQL; Databricks loads it into
bronze, silver and gold tables, publishes KPIs as Unity Catalog metric views and serves them in
dashboards. All data is synthetic.

![Platform architecture](docs/diagrams/architecture.svg)

*Laptop to GitHub to Databricks. A pull request deploys the changed projects to DEV once CI passes;
a merge to `main` deploys to PROD after a manual approval. Each environment has its own Free Edition
workspace (catalogs `dev` and `prod`). DEV bronze is a frozen copy of PROD bronze, shared through Delta
Sharing (`prod_bronze` to `prod_share`).*

## Projects

Each folder in `projects/` is one bundle that deploys on its own.

| Project | What it answers | Dashboard |
|---|---|---|
| [core](projects/core/README.md) | Shared dimensions: store, product, brand, supplier, DC, transporter, date | none |
| [sales](projects/sales/README.md) | How much do we sell, in stores and online? | Sales & Store Performance |
| [inventory](projects/inventory/README.md) | Is the stock right? Shrink, scrap, near expiry | Inventory |
| [finance](projects/finance/README.md) | Do stores make money and are we on budget? | Finance |
| [scm](projects/scm/README.md) | Do suppliers and DCs deliver on time? | Supply Chain |
| [merchandising](projects/merchandising/README.md) | Do promotions, prices and range pay off? Rafaksi | Merchandising & Pricing |
| [store_ops](projects/store_ops/README.md) | Are stores staffed right? Audits, safety, cash | Store Operations |
| [crm](projects/crm/README.md) | Members, loyalty, campaigns, customer service | Customer & Loyalty |
| [forecasting](projects/forecasting/README.md) | Weekly demand forecast per store and category, and its accuracy | Demand Forecast |
| [retail_overview](projects/retail_overview/README.md) | How is the whole business doing? Health score, alerts, company P&L | Retail Overview |
| [orchestration](projects/orchestration/README.md) | Job `retail_daily`: runs every project job in order (PROD, 05:45 UTC) | none |
| [governance](projects/governance/README.md) | Who sees which rows and costs (ABAC on `prod`) | none |
| [platform_ops](projects/platform_ops/README.md) | Are jobs, loads and data rules healthy? Cost, usage, audit. SQL alerts | Platform Ops, Platform Usage & Governance |

Business users can also ask the sales metric views questions in plain language (Genie space in `sales`).

## Get started

**Read the code and run the tests** (no workspace needed):

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt    # macOS/Linux: .venv/bin/python
.venv/Scripts/python -m pytest
```

**Deploy a project to DEV** (after the one-time [setup](docs/setup.md); profile `dev`):

```bash
bash scripts/bundle.sh sales dev validate
bash scripts/bundle.sh sales dev deploy
bash scripts/bundle.sh sales dev run
bash scripts/bundle.sh sales dev verify
```

PROD is deployed by GitHub Actions only.

## Documentation

| I want to... | Read |
|---|---|
| Understand the platform in 15 minutes | [How it works](docs/how-it-works.md) |
| Install everything from zero | [Setup guide](docs/setup.md) |
| Deploy, run, roll back, grant access, fix an error | [Runbook](docs/runbook.md) |
| Know where every credential lives and how to rotate it | [Secrets](docs/secrets.md) |
| See the design decisions and Free Edition limits | [Architecture](docs/architecture.md) |
| Read or change a dashboard | [Dashboard guide](docs/dashboards.md) |
| Look up a source table, a gold table or the daily simulation | [Data contracts](docs/data-contracts.md) |
| Look up a KPI | [KPI catalog](docs/kpi-catalog.md) (list, generated) and [KPI definitions](docs/kpi-definitions.md) (formulas) |
| See how it would run on a paid Databricks account | [Production on a paid account](docs/production-paid-databricks.md) |
| Change a diagram | [Diagram style](docs/diagrams/README.md) |

## Repository layout

```text
.github/workflows/    ci.yml, deploy-dev.yml, deploy-prod.yml, _deploy.yml, oltp-simulator.yml, token-expiry.yml
projects/<project>/   one bundle: databricks.yml, resources/, src/, dashboards/, tests/
  src/ingestion/      sources.yml: JDBC source tables and load types
  src/tables/         tables.yml registry + SELECT files (silver, gold)
  src/quality/        dq_checks.yml: DQX rules
  src/metric_views/   Unity Catalog metric views (the KPI formulas)
simulator/            Neon OLTP simulator and its SQL migrations
shared/python/        platform_common: job factory, ingestion, table builder, DQX, governance, dashboards
templates/project/    skeleton for a new project (scripts/new_project.sh <name>)
scripts/              CI-agnostic tooling (bundle.sh, build_dashboards.py, build_kpi_docs.py, ...)
catalog/kpis.yml      the one list of KPIs; docs/kpi-catalog.md is generated from it
docs/                 documentation and SVG diagrams
```
