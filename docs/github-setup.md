# GitHub setup

One-time setup, done in the GitHub, Databricks and Neon web UIs. It takes about 20 minutes.
The details of every credential are in [secrets.md](secrets.md).

1. [Repository and branches](#1-repository-and-branches)
2. [Databricks tokens](#2-databricks-tokens)
3. [Secrets](#3-secrets)
4. [Environments](#4-environments)
5. [Neon source and secret scope](#5-neon-source-and-secret-scope)
6. [Branch rules](#6-branch-rules)
7. [First run](#7-first-run)

## 1. Repository and branches

| Setting | Value | Why |
|---|---|---|
| Visibility | **Public** | On the Free plan, environment secrets and required reviewers only work in public repositories. The repository contains no secrets. |
| Branches | `main` (PROD), `develop` (DEV) | Merging to each branch deploys to its environment. |
| Default branch | `main` | Scheduled workflows (the OLTP simulator) run only from the default branch. |

**Private repository?** On GitHub Free a private repository loses environment secrets (move
them to repository secrets), the `prod` required reviewer (PROD deploys without approval) and
free Actions minutes (about 2,000 per month). GitHub Pro or Team brings environment secrets
back, but required reviewers on private repositories need GitHub Enterprise.

## 2. Databricks tokens

In Databricks, go to **Settings → Developer → Access tokens → Generate new token** and
create two tokens:

| Token name | Lifetime | Used by |
|---|---|---|
| `github-ci-dev` | 90 days | CI validation and Deploy DEV |
| `github-ci-prod` | 90 days | Deploy PROD |

Never paste tokens into chat, issues or code; enter them only in the GitHub secret form.
Rotation is described in [secrets.md](secrets.md#6-rotation).

## 3. Secrets

**Settings → Secrets and variables → Actions → Repository secrets**

| Name | Value |
|---|---|
| `DATABRICKS_HOST` | workspace URL, e.g. `https://dbc-xxxxxxxx-xxxx.cloud.databricks.com` |
| `DATABRICKS_TOKEN` | the `github-ci-dev` token |

## 4. Environments

**Settings → Environments → New environment**

| Environment | Deployment branches | Protection rules | Environment secrets |
|---|---|---|---|
| `dev` | `develop` | none | none (uses the repository secrets) |
| `prod` | `main` | **Required reviewers**: you or your team | `DATABRICKS_TOKEN` = the `github-ci-prod` token |
| `neon-prod` | `main` | none (the simulator runs on a schedule) | `NEON_DATABASE_URL` = the Neon `app_writer` connection string |

* The `prod` environment secret overrides the repository secret with the same name, so
  PROD jobs use the PROD token automatically.
* If you are the only reviewer, leave **Prevent self-review** unchecked so you can approve
  your own deployments.

## 5. Neon source and secret scope

Follow [secrets.md §4–5](secrets.md#4-neon-database-roles):

1. In Neon, create database `sales` owned by `app_writer`, and the read-only role
   `lakehouse_ro` **with SQL**.
2. Put the `app_writer` connection string in environment `neon-prod` (above).
3. Create the Databricks secret scope `neon-prod` with keys `host`, `database`, `user`,
   `password`.
4. Run **Actions → OLTP simulator → Run workflow** with `migrate`, then `seed`.

## 6. Branch rules

**Settings → Rules → Rulesets → New branch ruleset**, targeting `main` and `develop`:

* Require a pull request before merging.
* Require status checks to pass: **Lint and unit tests**. Add **Validate bundle · sales**
  after it has run once.
* Block force pushes.

## 7. First run

1. Run `scripts/bootstrap_uc.sql` once in the Databricks SQL editor (schemas `bronze`,
   `silver`, `gold`, `ops` in `dev` and `prod`).
2. Create a feature branch, change something small, and open a pull request into
   `develop`. Check that **CI** is green.
3. Merge it. **Deploy DEV** deploys `sales` to `/Workspace/databricks-platform/dev/sales`
   and tags `deploy/dev/sales`.
4. Open a pull request from `develop` to `main` and merge it.
5. Approve the waiting **Deploy PROD** run. It deploys to
   `/Workspace/databricks-platform/prod/sales` and tags `release/sales/<timestamp>`.
