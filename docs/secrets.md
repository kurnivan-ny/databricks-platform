# Secrets

For: whoever owns the platform credentials. Every credential, how to check it, how to rotate it and
what to do if one leaks. To **create** them the first time, use the [setup guide](setup.md).

![Setup map](diagrams/setup-map.svg)

## What exists

| Secret | Stored in | Used by | Can do |
|---|---|---|---|
| `DEV_DATABRICKS_HOST` | GitHub repository secret | CI, Deploy DEV, Token expiry check | nothing alone (the DEV workspace URL) |
| `DEV_DATABRICKS_TOKEN` | GitHub repository secret | CI, Deploy DEV, Token expiry check | act in the DEV workspace as the token owner |
| `DATABRICKS_HOST` | GitHub repository secret | CI (PROD validate), Deploy PROD, Token expiry check | nothing alone (the PROD workspace URL) |
| `DATABRICKS_TOKEN` | GitHub environment `prod` (or repository secret) | Deploy PROD, Token expiry check | act in the PROD workspace as the token owner |
| `NEON_DATABASE_URL` | GitHub environment `neon-prod` | OLTP simulator | read/write Neon database `sales` (`app_writer`) |
| `host`, `database`, `user`, `password` | Databricks secret scope `neon-prod` (PROD workspace) and `neon-dev` (DEV workspace) | job task `ingest_neon` | **read only** every simulator schema (`lakehouse_ro`) |
| profiles `free-edition` (PROD) and `dev` (DEV) | `~/.databrickscfg` on your laptop | `scripts/bundle.sh`, `databricks` CLI | act in that workspace as you |

Why two Databricks tokens? DEV and PROD are different workspaces. Free Edition has no
service principals, so CI uses personal access tokens.

## Check without showing the value

```bash
databricks current-user me --profile free-edition   # local token works
databricks secrets list-secrets neon-prod           # 4 keys, dates only
```

```sql
-- Neon SQL Editor: the read-only login really is read-only
SELECT has_table_privilege('lakehouse_ro', 'pos.transactions', 'SELECT');  -- true
SELECT has_table_privilege('lakehouse_ro', 'pos.transactions', 'INSERT');  -- false
```

In job logs every secret value prints as `[REDACTED]`. Because the database is named
`sales`, a table name such as `sales_pos_stores` shows as `[REDACTED]_pos_stores`; only the
log is affected.

## Rotate

The **Token expiry check** workflow (Mondays 07:00 UTC) fails 14 days before a Databricks
token expires, and GitHub emails you. Run it any time from **Actions**.

| Secret | When | Steps |
|---|---|---|
| Databricks CI token | before 90 days | 1. Generate a new token in that workspace. 2. Replace the secret: `DEV_DATABRICKS_TOKEN` (repository secret) for DEV, `DATABRICKS_TOKEN` (environment `prod`) for PROD. 3. Run **Deploy DEV** (or approve a PROD run). 4. Revoke the old token. |
| `lakehouse_ro` password | yearly or when exposed | 1. Neon SQL Editor: `ALTER ROLE lakehouse_ro WITH PASSWORD '<new>';` 2. `databricks secrets put-secret neon-prod password` in the PROD workspace, and `neon-dev` in the DEV workspace (`--profile dev`). 3. Run a job, check `ops.ingestion_runs`. |
| `app_writer` password | yearly or when exposed | 1. Neon **Roles → app_writer → Reset password**. 2. Put the new connection string in `neon-prod` → `NEON_DATABASE_URL`. 3. Run **OLTP simulator** with `tick`. |
| Neon host | new Neon branch or project | Update `host` in `neon-prod` and `neon-dev`, and `NEON_DATABASE_URL`. |

Do steps 1 and 2 of a password change together: in between, jobs fail with
`password authentication failed`.

## If a secret leaks

1. **Revoke it first** (delete the token, or change the password as above). This is what
   makes it harmless; deleting a commit is not enough, forks and caches keep it.
2. Store the new value and re-run the affected workflow or job.
3. Look for misuse: Databricks **Access tokens** (last used), Neon **Monitoring**, GitHub
   **Actions** history.

## Rules

* Secrets live only in GitHub secrets, the Databricks secret scope and `~/.databrickscfg`.
  Never in code, YAML, notebooks, issues, pull requests or chat; a unit test fails if a
  token pattern is committed.
* Never `echo` or print a secret; check that it exists with `list-secrets`.
* One login per consumer: the simulator writes, Databricks only reads.
* Use the **direct** Neon endpoint (no `-pooler`).
* Pull requests from forks get no secrets; CI validates and deploys only same-repository
  pull requests.
* On GitHub Free keep the repository **public**: a private one loses environment secrets
  and the PROD approval.
