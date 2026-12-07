# Secrets and credentials

Every credential the platform uses: what it is, where it is stored, how to create it and how
to rotate it. **No secret is ever stored in this repository**: a unit test fails if a token
pattern is committed, and Databricks redacts secret values in job logs.

1. [Inventory](#1-inventory)
2. [Databricks personal access tokens](#2-databricks-personal-access-tokens)
3. [GitHub secrets and environments](#3-github-secrets-and-environments)
4. [Neon database roles](#4-neon-database-roles)
5. [Databricks secret scope `neon-prod`](#5-databricks-secret-scope-neon-prod)
6. [Rotation](#6-rotation)
7. [If a secret leaks](#7-if-a-secret-leaks)
8. [Rules](#8-rules)

## 1. Inventory

| Secret | Stored in | Used by | Gives access to |
|---|---|---|---|
| `DATABRICKS_HOST` | GitHub repository secret | CI, Deploy DEV, Deploy PROD | nothing on its own (the workspace URL) |
| `DATABRICKS_TOKEN` (DEV) | GitHub repository secret | CI, Deploy DEV | the workspace, as the token owner |
| `DATABRICKS_TOKEN` (PROD) | GitHub environment `prod` | Deploy PROD | the workspace, as the token owner |
| `NEON_DATABASE_URL` | GitHub environment `neon-prod` | OLTP simulator workflow | Neon database `sales`, read/write (`app_writer`) |
| `host`, `database`, `user`, `password` | Databricks secret scope `neon-prod` | job task `ingest_neon` (DEV and PROD) | Neon schema `pos`, read-only (`lakehouse_ro`) |
| Local profile `free-edition` | `~/.databrickscfg` on your laptop | `scripts/bundle.sh`, `databricks` CLI | the workspace, as you |

```text
GitHub Actions ──DATABRICKS_TOKEN──▶ Databricks workspace ──secret scope neon-prod──▶ Neon (read-only)
GitHub Actions ──NEON_DATABASE_URL─────────────────────────────────────────────────▶ Neon (read/write)
```

## 2. Databricks personal access tokens

Free Edition has no service principals or account console, so CI authenticates with personal
access tokens (PATs).

**Create** in Databricks: **Settings → Developer → Access tokens → Generate new token**.

| Token comment | Lifetime | Store it in |
|---|---|---|
| `github-ci-dev` | 90 days | GitHub repository secret `DATABRICKS_TOKEN` |
| `github-ci-prod` | 90 days | GitHub environment `prod` → secret `DATABRICKS_TOKEN` |
| `local-cli` (optional) | 90 days | your local profile (`databricks configure --profile free-edition`) |

* The token is shown **once**. Copy it straight into the GitHub form or the CLI prompt; never
  into a file, chat or issue.
* Both CI tokens belong to the same user, so they have the same rights. Separate tokens
  still let you revoke or rotate DEV and PROD independently.
* Check a token locally without printing it:

  ```bash
  databricks current-user me --profile free-edition
  ```

## 3. GitHub secrets and environments

Open the repository on GitHub → **Settings**.

### Repository secrets

**Secrets and variables → Actions → Repository secrets → New repository secret**

| Name | Value |
|---|---|
| `DATABRICKS_HOST` | workspace URL, e.g. `https://dbc-xxxxxxxx-xxxx.cloud.databricks.com` (no trailing `/`) |
| `DATABRICKS_TOKEN` | the `github-ci-dev` token |

### Environments

**Environments → New environment**

| Environment | Deployment branches | Protection rules | Secrets |
|---|---|---|---|
| `dev` | no restriction (pull request branches) | none | none: uses the repository secrets |
| `prod` | `main` | **Required reviewers**: you | `DATABRICKS_TOKEN` = the `github-ci-prod` token |
| `neon-prod` | `main` | **none** (the schedule must run unattended) | `NEON_DATABASE_URL` = the `app_writer` connection string |

* An environment secret overrides a repository secret with the same name, so PROD jobs use
  the PROD token automatically.
* If you are the only reviewer, leave **Prevent self-review** unchecked.
* `neon-prod` must have no reviewer: the simulator runs on a schedule every 2 hours, and an
  approval gate would block every run.
* On the GitHub **Free plan**, environment secrets and required reviewers only work in
  **public** repositories. Making the repository private on Free disables both; see
  [GitHub setup](github-setup.md#1-repository-and-branches).

## 4. Neon database roles

The source database is Neon project (AWS us-east-2), branch `main`, database `sales`.

| Role | Created with | Rights | Used by |
|---|---|---|---|
| `app_writer` | Neon console (**Roles → New role**), owner of database `sales` | read/write, runs migrations | simulator (`NEON_DATABASE_URL`) |
| `lakehouse_ro` | **SQL only** (below) | `USAGE` + `SELECT` on schema `pos` (migration V003) | Databricks (`neon-prod` scope) |
| `lakehouse_reader` | SQL, `NOLOGIN` | none that matter; exists only because migration V002 grants to it | nobody |

> **Create `lakehouse_ro` with SQL, never in the Neon console.** Every console-created role
> is a member of `neon_superuser`, which can write all data and create roles.

**Create the read-only role.** Neon console → **SQL Editor**, branch `main`, database
`sales`:

```sql
CREATE ROLE lakehouse_ro WITH LOGIN PASSWORD '<24+ random characters>';
CREATE ROLE lakehouse_reader NOLOGIN;   -- only if it does not exist yet
```

Generate the password locally, e.g. `python -c "import secrets; print(secrets.token_urlsafe(24))"`,
and paste it into the SQL editor and the secret scope only. Then run the simulator workflow
with `migrate`; it grants `lakehouse_ro` read access.

**Get the `app_writer` connection string.** Neon console → **Connect**: branch `main`,
database `sales`, role `app_writer`, **Connection pooling off** (the direct endpoint, without
`-pooler`). It looks like:

```text
postgresql://app_writer:<password>@ep-<id>.us-east-2.aws.neon.tech/sales?sslmode=require
```

Paste it into GitHub environment `neon-prod` → `NEON_DATABASE_URL`.

**Check the read-only role** (in the Neon SQL Editor, logged in as `lakehouse_ro`, or from
Databricks):

```sql
SELECT has_table_privilege('lakehouse_ro', 'pos.transactions', 'SELECT');  -- true
SELECT has_table_privilege('lakehouse_ro', 'pos.transactions', 'INSERT');  -- false
```

## 5. Databricks secret scope `neon-prod`

The `ingest_neon` task reads four keys from the scope set by the bundle variable
`neon_secret_scope` (`neon-prod` for both targets; DEV reads the same source because the
login is read-only). It builds `jdbc:postgresql://<host>:5432/<database>?sslmode=require`.

| Key | Value |
|---|---|
| `host` | the direct endpoint host only, e.g. `ep-<id>.us-east-2.aws.neon.tech` (no `postgresql://`, no port, no `-pooler`) |
| `database` | `sales` |
| `user` | `lakehouse_ro` |
| `password` | the `lakehouse_ro` password |

**Create** with the Databricks CLI (local profile). Commands that take `--string-value`
print nothing; for the password, leave it out and enter the value at the prompt so it is not
saved in your shell history:

```bash
databricks secrets create-scope neon-prod
databricks secrets put-secret neon-prod host     --string-value ep-<id>.us-east-2.aws.neon.tech
databricks secrets put-secret neon-prod database --string-value sales
databricks secrets put-secret neon-prod user     --string-value lakehouse_ro
databricks secrets put-secret neon-prod password             # prompts for the value
```

**Check** (shows key names and dates, never values):

```bash
databricks secrets list-scopes
databricks secrets list-secrets neon-prod
```

Then run the job (`bash scripts/bundle.sh sales dev run`) and check
`dev.ops.ingestion_runs` for `status = 'SUCCESS'`.

* The job runs as the deploying user, who created the scope and can read it. A scope created
  by someone else needs `databricks secrets put-acl neon-prod <user> READ`.
* In job logs every secret value prints as `[REDACTED]`. Because the database is named
  `sales`, table names such as `sales_pos_stores` print as `[REDACTED]_pos_stores`; only the
  log display is affected.

## 6. Rotation

The **Token expiry check** workflow (`.github/workflows/token-expiry.yml`, Mondays 07:00
UTC) lists the CI user's tokens (metadata only) and fails 14 days before any of them
expires; GitHub then emails you. Run it any time from **Actions → Token expiry check**.

| Secret | When | Steps |
|---|---|---|
| Databricks CI tokens | before the 90 days expire | 1. Create a new token. 2. Update `DATABRICKS_TOKEN` (repository secret for DEV, environment `prod` for PROD). 3. Run **Deploy DEV** manually (and approve a PROD run) to confirm. 4. Revoke the old token under **Access tokens**. |
| `lakehouse_ro` password | yearly, or when exposed | 1. Neon SQL Editor: `ALTER ROLE lakehouse_ro WITH PASSWORD '<new>';` 2. `databricks secrets put-secret neon-prod password`. 3. Run the sales job and check `ops.ingestion_runs`. |
| `app_writer` password | yearly, or when exposed | 1. Neon console → **Roles → app_writer → Reset password**. 2. Copy the new direct connection string into GitHub `neon-prod` → `NEON_DATABASE_URL`. 3. Run **OLTP simulator** with `tick`. |
| Neon host | when the endpoint changes (new branch or project) | Update `neon-prod` → `host` and `NEON_DATABASE_URL`. |

Between steps 1 and 2 of a password change, the job or simulator fails with
`password authentication failed`; finish both steps together.

## 7. If a secret leaks

1. **Revoke first.** Databricks token: delete it under **Access tokens**. Neon password:
   change it (table above).
2. Put the new value in GitHub or the secret scope (table above) and re-run the affected
   workflow or job.
3. If it was committed, removing the commit is not enough (forks and caches keep it); the
   revocation in step 1 is what makes it harmless.
4. Check for misuse: Databricks **Settings → Developer → Access tokens** (last used), Neon
   **Monitoring**, and GitHub **Actions** run history.

## 8. Rules

* Secrets live only in GitHub Secrets, Databricks secret scopes and your local
  `~/.databrickscfg`. Never in code, YAML, notebooks, issues, pull requests or chat.
* Never `echo` a secret in a workflow or print it in a notebook; use `databricks secrets
  list-secrets` to check that it exists.
* Use the **direct** Neon endpoint (no `-pooler`) for both logins.
* Give each consumer its own login: the simulator writes, Databricks only reads.
* Pull requests from forks never receive secrets; bundle validation runs only for
  same-repository pull requests.
