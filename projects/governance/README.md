# governance project

Attribute-based access control (ABAC) on the `prod` catalog: governed
tags, catalog-level policies and an access table. In `dev` the same job removes the policies, so development
data stays unrestricted. Dashboard: none (the Platform Usage & Governance dashboard is in [platform_ops](../platform_ops/README.md)).

## Rules

| Rule | Effect |
|---|---|
| Deny by default | a user without a row in `prod.governance.user_access` sees no rows |
| Region scope | tables with `region` and no `store_id`: users see their regions |
| Store scope | tables with `store_id`: a region user sees their regions, a store manager only their store(s). Tag values `store_region` (on `region`) and `store` (on `store_id`) |
| Costs masked | `confidential` columns and everything derived (gross margin, operating profit, stock value, rafaksi, cash differences) are empty unless `can_see_cost` |
| Only `semantic` is granted | viewers read metric views and status views; `gold` is revoked; bronze, silver, `ops` and `governance` stay owner-only |
| Deployer exempt | the deploying identity sees everything, so jobs and `verify` work |

Metric views and dashboards follow automatically: they read the tagged gold tables and run with each
viewer's own credentials (`embed_credentials: false`). Grant access with the [runbook](../../docs/runbook.md#grant-or-revoke-data-access).

## Pieces

| Piece | Where | What it does |
|---|---|---|
| Governed tags `sensitivity`, `row_scope` | account, once ([setup step 2d](../../docs/setup.md#2-databricks)) | only the allowed values can be set: `sensitivity` = public, internal, confidential; `row_scope` = region, store_region, store |
| Column tags | `column_tags` in each project's `tables.yml`, set on every build | the tags above on the columns |
| Access table | `prod.governance.user_access` | user, region or store, `can_see_cost` |
| Functions | `prod.governance.region_filter`, `store_filter`, `cost_mask` | look up `current_user()` in the access table |
| Policies | `filter_by_region`, `filter_by_store` (row filters), `mask_confidential` (column mask), on the catalog | apply the functions to every tagged table, for `account users` except the deployer |
| Grants | `USE CATALOG`, `USE SCHEMA` + `SELECT` on `prod.semantic` | read access |

A table can have one row filter, so the region and store policies never match the same table: store-level tables tag `region` as `store_region`. Region-only tables (customer level, location-keyed facts) are not store-scoped, so a store manager sees none of their rows.

## How it runs

Job `governance_daily` is the last task of `retail_daily` (`run_if: ALL_DONE`; its own 05:30 schedule is paused) and CI runs it after every deploy. In order:

1. Tag audit: every gold column named `region` or `cogs...` and every required confidential column must carry its tag, otherwise the job fails and grants nothing.
2. Access table (created if missing, never overwritten), functions, policies.
3. Grants.

With `enforce_abac: "false"` (the `dev` target) it only drops the policies. `bash scripts/bundle.sh governance <target> verify` runs `verify.py`: in PROD the three policies must exist, no cost or region column may be untagged and the access table must exist; in DEV no policy may exist.

## Adding a protected column

Add a `column_tags` entry for the column in `tables.yml`. A new gold column named `region` or `cogs...` without a tag fails the governance job. Confidential money columns are listed in `REQUIRED_TAGS` in `shared/python/platform_common/governance.py`; a unit test catches a missing tag before deploy. Other sensitive columns: tag them and they are masked; no policy change is needed.

## One-time setup

1. Create the governed tags in each account (DEV and PROD): [setup step 2d](../../docs/setup.md#2-databricks). `row_scope` needs `region`, `store_region` and `store` before projects that tag store tables are deployed.
2. Schema `governance` in `prod` (`scripts/bootstrap_uc.sql`) and in `dev` (`scripts/setup_dev_workspace.sh`).
3. The policies need serverless compute or Runtime 16.4+ for every reader; Free Edition is serverless only.

## Test plan with a second account

1. No row in `user_access`: dashboards are empty.
2. Add `('<email>', 'North', false, ...)`: only North stores; gross margin and COGS empty.
3. `UPDATE ... SET can_see_cost = true`: margins appear.
4. Replace the row by one with `region = 'North'`, `store_id = 'S001'` and `can_see_cost = false` (store manager): only
   Central Plaza, no costs, and region-only tables such as the customer pages are empty.
5. `DELETE` the row: empty again (next query).
