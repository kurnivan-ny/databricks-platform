# Databricks retail lakehouse

A retail data platform on Databricks Free Edition, deployed with Databricks Asset Bundles and
GitHub Actions. A simulated retail business writes to Neon PostgreSQL; Databricks loads it into
bronze, silver and gold tables, publishes KPIs as Unity Catalog metric views and serves them in
dashboards. All data is synthetic.

![Platform architecture](docs/diagrams/architecture.svg)

*A pull request deploys the changed projects to DEV once CI passes;
a merge to `main` deploys to PROD after a manual approval. Each environment has its own Free Edition
workspace (catalogs `dev` and `prod`). DEV bronze is a frozen copy of PROD bronze, shared through Delta
Sharing (`prod_bronze` to `prod_share`).*

## Projects

Each folder in `projects/` is one bundle that deploys on its own.

| Project | Covers | Dashboard |
|---|---|---|
| [core](projects/core/README.md) | Shared dimensions: store, product, brand, supplier, DC, transporter, date | none |
| [sales](projects/sales/README.md) | Store and online sales, traffic, baskets, payments | Sales & Store Performance |
| [inventory](projects/inventory/README.md) | Stock, stockouts, shrink, scrap, near expiry | Inventory |
| [finance](projects/finance/README.md) | Store and company P&L, budget, capex, working capital | Finance |
| [scm](projects/scm/README.md) | Suppliers, DCs, transport, online fulfilment | Supply Chain |
| [merchandising](projects/merchandising/README.md) | Promotions, prices, range, vendors, rafaksi | Merchandising & Pricing |
| [store_ops](projects/store_ops/README.md) | Staffing, attendance, audits, safety, cash | Store Operations |
| [crm](projects/crm/README.md) | Members, loyalty, campaigns, vouchers, customer service | Customer & Loyalty |
| [forecasting](projects/forecasting/README.md) | Weekly demand forecast per store and category, and its accuracy | Demand Forecast |
| [retail_overview](projects/retail_overview/README.md) | Store health score, alerts, recommendations, company P&L | Retail Overview |
| [orchestration](projects/orchestration/README.md) | Job `retail_daily`: runs every project job in order (PROD, 05:45 UTC) | none |
| [governance](projects/governance/README.md) | Row and cost access (ABAC on `prod`) | none |
| [platform_ops](projects/platform_ops/README.md) | Job runs, loads, data quality, cost, usage, audit, SQL alerts | Platform Ops, Platform Usage & Governance |

![Retail Overview dashboard](docs/images/dashboards/retail-overview.png)

*Retail Overview in PROD. One picture of every dashboard: [dashboard gallery](docs/dashboard-gallery.md).*

Business users can also ask the sales metric views questions in plain language (Genie space in `sales`).

## Get started

Run the tests (no workspace needed):

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt    # macOS/Linux: .venv/bin/python
.venv/Scripts/python -m pytest
```

Deploy a project to DEV, after the one-time [setup](docs/setup.md) (CLI profile `dev`):

```bash
bash scripts/bundle.sh sales dev validate
bash scripts/bundle.sh sales dev deploy
bash scripts/bundle.sh sales dev run
bash scripts/bundle.sh sales dev verify
```

PROD is deployed by GitHub Actions only.

## Documentation

| Topic | Page |
|---|---|
| Tour of the platform and the bundle files | [How it works](docs/how-it-works.md) |
| Installation | [Setup guide](docs/setup.md) |
| Deploying, running, rolling back, access, troubleshooting | [Runbook](docs/runbook.md) |
| Credentials: where they are, how to rotate them | [Secrets](docs/secrets.md) |
| Design decisions and Free Edition limits | [Architecture](docs/architecture.md) |
| Reading and changing a dashboard | [Dashboard guide](docs/dashboards.md) |
| Pictures of the dashboards | [Dashboard gallery](docs/dashboard-gallery.md) |
| Source tables, naming rules, the daily simulation | [Data contracts](docs/data-contracts.md) |
| KPIs | [KPI catalog](docs/kpi-catalog.md) (list, generated) and [KPI definitions](docs/kpi-definitions.md) (formulas) |
| Running it on a paid Databricks account | [Production on a paid account](docs/production-paid-databricks.md) |
| Changing a diagram | [Diagram style](docs/diagrams/README.md) |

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
