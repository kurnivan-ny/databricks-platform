# Setup guide

For: someone installing the platform from zero. It takes about one hour, in web UIs plus a few
commands. Every secret goes into one of the boxes below and **never into Git**. Day-to-day work is in the [runbook](runbook.md).

![Setup map](diagrams/setup-map.svg)

| Step | Where | You end up with |
|---|---|---|
| [1. Laptop](#1-laptop) | your computer | Python environment, Databricks CLI |
| [2. Databricks](#2-databricks) | PROD workspace (+ a second one for DEV) | schemas, CI tokens, a CLI login, governed tags |
| [3. Neon](#3-neon) | Neon console | database `sales`, a writer and a read-only login |
| [4. Secret scope](#4-databricks-secret-scope) | Databricks CLI | scopes `neon-prod` and `neon-dev` with the read-only login |
| [5. GitHub](#5-github) | repository settings | secrets, environments, branch rules |
| [6. First run](#6-first-run) | GitHub Actions | source data, DEV and PROD deployed |

Accounts you need (all free): GitHub, **two** [Databricks Free Edition](https://www.databricks.com/learn/free-edition)
accounts (one workspace for PROD, one for DEV: a free metastore holds only 500 objects) and
[Neon](https://neon.tech).

## 1. Laptop

1. Install Python 3.11+, Git and VS Code.
2. Install the Databricks CLI at the version in `.databricks-cli-version`:
   * Linux/macOS: `bash scripts/install_databricks_cli.sh`
   * Windows: download `databricks_cli_<version>_windows_amd64.zip` from the CLI's GitHub
     releases and put `databricks.exe` on your PATH.
3. Create the Python environment and run the tests:

   ```bash
   python -m venv .venv
   .venv/Scripts/python -m pip install -r requirements-dev.txt   # macOS/Linux: .venv/bin/python
   .venv/Scripts/python -m pytest
   ```

Run commands from the repository root in Git Bash (Windows) or any POSIX shell.

## 2. Databricks

**2a. Schemas (PROD workspace).** Open the **SQL editor** and run `scripts/bootstrap_uc.sql`. It creates
`bronze`, `silver`, `gold`, `semantic` (metric views only), `ops` and `governance` in the catalog `prod`.
DEV has its own workspace, catalog `dev` and bronze copy (Delta Sharing `prod_bronze` to
`prod_share`): set it up after PROD with [runbook: DEV workspace](runbook.md#dev-workspace).

**2b. Tokens.** **Settings → Developer → Access tokens → Generate new token**. In the **PROD** workspace:

| Comment | Lifetime | Goes to |
|---|---|---|
| `github-ci-prod` | 90 days | GitHub environment `prod` → `DATABRICKS_TOKEN` (step 5) |
| `local-cli` | 90 days | your CLI login (below) |

The DEV workspace gets its own `github-ci-dev` (GitHub secret `DEV_DATABRICKS_TOKEN`) and
`local-cli` tokens in the runbook's DEV steps.

A token is shown **once**: paste it straight into the GitHub form or the CLI prompt, never
into a file or chat.

**2c. CLI login.**

```bash
databricks configure --profile free-edition    # asks for the workspace URL and the local-cli token
export DATABRICKS_CONFIG_PROFILE=free-edition  # PowerShell: $env:DATABRICKS_CONFIG_PROFILE="free-edition"
databricks current-user me                     # prints your user: it works
```

**2d. Governed tags** (for ABAC, once per account):

```bash
databricks api post /api/2.1/tag-policies --json '{"tag_key": "sensitivity", "values": [{"name": "public"}, {"name": "internal"}, {"name": "confidential"}]}'
databricks api post /api/2.1/tag-policies --json '{"tag_key": "row_scope", "values": [{"name": "region"}, {"name": "store_region"}, {"name": "store"}]}'
```

An account that already has `row_scope` with only `region` (created before store scope) needs the
two new values: edit the tag in **Catalog -> Governed tags** (or `databricks api patch
/api/2.1/tag-policies/row_scope` with the full `values` list) before deploying the projects.

## 3. Neon

1. **Create a project** (region AWS us-east-2), keep branch `main`.
2. **Create the writer.** **Roles → New role** `app_writer`, then **Databases → New
   database** `sales` owned by `app_writer`.
3. **Create the read-only login with SQL** (never in the console: console roles become
   `neon_superuser`). **SQL Editor**, branch `main`, database `sales`:

   ```sql
   CREATE ROLE lakehouse_ro WITH LOGIN PASSWORD '<24+ random characters>';
   ```

   Make a password with `python -c "import secrets; print(secrets.token_urlsafe(24))"` and
   keep it for step 4. The migrations later give `lakehouse_ro` `SELECT` on the simulator
   schemas, nothing else.
4. **Copy the writer connection string.** **Connect** → branch `main`, database `sales`,
   role `app_writer`, **connection pooling off**. It looks like
   `postgresql://app_writer:<password>@ep-<id>.us-east-2.aws.neon.tech/sales?sslmode=require`.
   Keep it for step 5 (`NEON_DATABASE_URL`).

## 4. Databricks secret scope

The jobs read Neon through the scope `neon-prod` in the PROD workspace (the read-only login). The DEV workspace has the same scope under the name `neon-dev`, created by `scripts/setup_dev_workspace.sh` ([runbook](runbook.md#dev-workspace)).

```bash
databricks secrets create-scope neon-prod
databricks secrets put-secret neon-prod host     --string-value ep-<id>.us-east-2.aws.neon.tech
databricks secrets put-secret neon-prod database --string-value sales
databricks secrets put-secret neon-prod user     --string-value lakehouse_ro
databricks secrets put-secret neon-prod password             # asks for the value: not in shell history
databricks secrets list-secrets neon-prod                    # shows the 4 keys, never the values
```

`host` is the host only: no `postgresql://`, no port, no `-pooler`.

## 5. GitHub

Repository → **Settings**.

**5a. General.** Visibility **public** (on GitHub Free, environment secrets and required
reviewers only work in public repositories; the repository holds no secrets). Default branch
`main`.

**5b. Repository secrets.** **Secrets and variables → Actions → New repository secret**:

| Name | Value |
|---|---|
| `DATABRICKS_HOST` | PROD workspace URL, e.g. `https://dbc-xxxxxxxx-xxxx.cloud.databricks.com` (no trailing `/`) |
| `DEV_DATABRICKS_HOST` | DEV workspace URL |
| `DEV_DATABRICKS_TOKEN` | the DEV workspace `github-ci-dev` token |

**5c. Environments.** **Environments → New environment**:

| Environment | Deployment branches | Protection | Secret |
|---|---|---|---|
| `dev` | no restriction | none | none (uses the `DEV_DATABRICKS_*` repository secrets) |
| `prod` | `main` | **Required reviewers**: you (leave *Prevent self-review* off) | `DATABRICKS_TOKEN` = `github-ci-prod` token |
| `neon-prod` | `main` | **none** (the simulator runs on a schedule) | `NEON_DATABASE_URL` = the `app_writer` string |

`DATABRICKS_TOKEN` exists only in the `prod` environment, so DEV jobs can never reach PROD.

**5d. Branch rules.** **Rules → Rulesets → New branch ruleset**, target `main`: require a
pull request, require the status check **Lint and unit tests**, block force pushes.

## 6. First run

1. **Source data.** **Actions → OLTP simulator → Run workflow**: first `migrate`, then
   `seed` (history from `2025-01-01`). After that it runs `tick` every 2 hours
   by itself.
2. **PROD.** **Actions → Deploy PROD → Run workflow** once per project, in this order:
   `core`, `sales`, `store_ops`, `inventory`, `scm`, `merchandising`, `finance`, `crm`, `forecasting`, `retail_overview`, `governance`, `platform_ops`, then `orchestration` last (ref `main`). Approve each
   run. Later, every merge deploys only the projects it changes. From then on the PROD batch
   is the single job `retail_daily` (05:45 UTC), not the project schedules.
3. **DEV.** Follow the [DEV workspace steps](runbook.md#dev-workspace) once, then **Actions →
   Deploy DEV → Run workflow** with `all`. Later, every pull request deploys its projects
   to DEV when CI is green.
4. **Access.** In the SQL editor, add the people who may read PROD (deny by default):

   ```sql
   INSERT INTO prod.governance.user_access
   VALUES ('someone@example.com', '*', true, 'Analyst, all regions with costs', current_timestamp());
   ```

## Check that it works

| Check | Where | Good |
|---|---|---|
| Jobs ran | Databricks **Jobs & Pipelines** | the latest `retail_daily` run succeeded |
| Ingestion | *Platform Ops* dashboard → Ingestion | every source `SUCCESS` |
| Dashboards | every business dashboard (Retail Overview, Sales, Inventory, Finance, Supply Chain, Merchandising, Store Operations, Customer & Loyalty, Demand Forecast) | KPI cards filled, LY shown |
| Every dashboard query | the **Deploy PROD** run (its *Verify* step) | green; locally for DEV: `bash scripts/bundle.sh <project> dev verify` → `0 failures` |

Something wrong? See [Troubleshooting](runbook.md#troubleshooting). Every secret, its
rotation and what to do if one leaks: [Secrets](secrets.md).
