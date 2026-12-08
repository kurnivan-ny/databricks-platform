# Databricks CI/CD platform

A local-first CI/CD platform built on **Databricks Free Edition**, **Databricks
Asset Bundles** and **GitHub Actions**.

* Every project under `projects/` is an independent bundle, deployed separately.
* DEV and PROD share one workspace and are separated by Unity Catalog catalogs (`dev`,
  `prod`).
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
Databricks workspace using a personal access token held in GitHub Secrets. The sales data
comes from a simulated point-of-sale database in Neon PostgreSQL, ingested over JDBC.*

## Documentation

New here? Start with **[How it works](docs/how-it-works.md)**, a plain-language tour of the
platform, `databricks.yml` and the bundle resources.

| Document | Read it for |
|---|---|
| [How it works](docs/how-it-works.md) | Beginner guide: the big picture, DEV vs PROD, what each bundle file does, every resource type a bundle can deploy |
| [Architecture](docs/architecture.md) | Design decisions, Free Edition constraints, workspace layout, limitations |
| [Runbook](docs/runbook.md) | Local setup, deploy/run/verify, rollback, Neon source, ingestion, data quality, troubleshooting |
| [GitHub setup](docs/github-setup.md) | One-time setup: tokens, environments, approval, Neon source, branch rules |
| [Secrets](docs/secrets.md) | Every credential: where it lives, how to create, check and rotate it |
| [Dashboard guide](docs/dashboards.md) | How to read the Sales, Inventory and Finance dashboards (cards, filters, access) and how to change them |
| [KPI definitions](docs/kpi-definitions.md) | Formulas for net sales, SSSG, gross margin, sales/m², traffic, conversion, ATV, UPT, ASP, … |
| [Sales project](projects/sales/README.md) | What the `sales` bundle contains |
| [Finance project](projects/finance/README.md) | Store P&L: net sales vs budget, margins, operating expenses and profit |
| [Inventory project](projects/inventory/README.md) | Stock on hand, days of cover, stockouts and turnover from the Neon back-office stock movements |
| [Governance project](projects/governance/README.md) | ABAC on `prod`: region row filter, cost mask, access table |
| [Platform Ops project](projects/platform_ops/README.md) | The Platform Ops dashboard (ingestion, data quality, access & usage), SQL alerts, retention |

## Repository layout

```text
.github/workflows/    ci.yml · deploy-dev.yml · deploy-prod.yml · _deploy.yml (reusable) · oltp-simulator.yml
projects/<project>/   one Databricks Asset Bundle per project (databricks.yml)
  resources/          job, dashboard
  src/ingestion/      sources.yml: JDBC source tables and their load types
  src/quality/        dq_checks.yml: DQX data-quality rules
  src/tables/         tables.yml registry + SQL SELECT files
  src/metric_views/   Unity Catalog metric views (KPI formulas)
  src/<package>/      project Python (Neon OLTP simulator, KPI reference, checks)
  src/jobs/           entrypoint.py: finds the code, runs platform_common.job_entrypoint
                      (+ the project's own commands)
  dashboards/         AI/BI dashboard templates
  tests/              unit tests
shared/python/        platform_common: job entrypoint, JDBC ingestion + ops log, table builder,
                      metric views, DQX, governance, retention, checks
templates/project/    skeleton of a new project (scripts/new_project.sh <name>)
scripts/              CI-agnostic tooling (bundle.sh, changed_projects.py, new_project.sh, ...)
docs/                 documentation and SVG diagrams
```

## Quick start

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt    # macOS/Linux: .venv/bin/python
.venv/Scripts/python -m pytest                                  # unit tests, no workspace needed

export DATABRICKS_CONFIG_PROFILE=free-edition                   # see docs/runbook.md
# the sales job also needs the Neon secret scope: docs/secrets.md
bash scripts/bundle.sh sales dev validate
bash scripts/bundle.sh sales dev deploy
bash scripts/bundle.sh sales dev run
bash scripts/bundle.sh sales dev verify
```

PROD is deployed by GitHub Actions only.
