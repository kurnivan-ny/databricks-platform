# governance project

Attribute-based access control (ABAC) on the `prod` catalog with Unity Catalog governed
tags, catalog-level policies and an access table. In `dev` the same job removes the
policies, so development data stays unrestricted.

## How it works

| Piece | Where | What it does |
|---|---|---|
| Governed tags `sensitivity`, `row_scope` | account (created once, see below) | the attributes; only the allowed values can be set |
| Column tags | `column_tags` in each project's `tables.yml`, set by the table builder on every build | `region` columns get `row_scope = region` (tables with no store column) or `store_region` and their `store_id` column `row_scope = store` (store-level tables); cost columns get `sensitivity = confidential` (sales: `cogs`; finance: COGS, expenses, margin, profit; inventory: `stock_value`; scm: `transport_cost`, `manpower_cost`; store_ops: `labour_cost`, `hourly_rate`; crm: `points_balance_end`, campaign `cost_allocated` / `closed_cost`; each with its `_py`) |
| Access table | `prod.governance.user_access` | who may see which regions or stores and whether they may see costs |
| Functions | `prod.governance.region_filter`, `store_filter`, `cost_mask` | look up `current_user()` in the access table |
| Policies | `filter_by_region`, `filter_by_store` (row filters), `mask_confidential` (column mask) **on catalog `prod`** | apply the functions to every table whose columns carry the tags, for `account users` except the deployer |
| Grants | `USE CATALOG prod`, `USE SCHEMA` + `SELECT` on `prod.gold` to `account users` | read access; rows and costs are then limited by the policies |

* **Store scope.** A store manager has a row with a `store_id` (and the store's region) in
  `user_access` and sees only the rows of that store in every table that has a `store_id`
  column (`filter_by_store`, function `store_filter(region, store_id)`: all regions `*`, or
  the user's region with `store_id` empty/`*`, or the user's own store). The region policy and
  the store policy never match the same table (a table can have one row filter): store-level
  tables tag `region` as `store_region`, so only `filter_by_store` matches them. Region-only
  tables (customer level, location-keyed facts) are not store-scoped: a store manager sees none
  of their rows. The access table gained a nullable `store_id` column; the job adds it to an
  existing table once.
* **Deny by default.** A user who is not in `user_access` sees no rows at all.
* **Costs masked.** Confidential columns and everything derived from them in the metric views
  (gross margin, operating profit, stock value, …) are empty unless `can_see_cost` is true.
* **The deployer is exempt** (`EXCEPT <run-as user>`): the jobs build and check the tables
  with the full data, and `verify` checks the dashboards with it.
* **Metric views and dashboards follow automatically.** Metric views read the tagged gold
  tables, and every dashboard runs with each viewer's own credentials
  (`embed_credentials: false`).
* **Only `semantic` is granted.** It holds the metric views and the status views
  (`data_status`, `<project>_data_coverage`), which read gold with their owner's rights.
  `gold` is revoked (`revoked_schemas`); bronze, silver, `ops` (Platform Ops) and
  `governance` stay owner-only. Gold columns must still be tagged: the policies filter and
  mask them when a view reads them.

The job `governance_daily` (the last task of the daily PROD batch `retail_daily`, see
[orchestration](../orchestration/README.md); its own 05:30 schedule is paused; CI runs it after
every deploy, after the project jobs) does, in this order:

1. **Tag audit**: every gold table column named `region` or `cogs…` must carry its tag,
   otherwise the job fails and grants nothing.
2. Access table (created if missing; never overwritten), functions, policies.
3. Grants.

With `enforce_abac: "false"` (the `dev` target) it only drops the policies.

After every deploy, `bash scripts/bundle.sh governance <target> verify` runs `verify.py`:
in PROD the three policies must exist, no cost or region column may be untagged and the access
table must exist; in DEV no policy may exist. Job failures email the deploying user.

## Manage access

Run in the SQL editor as the owner. The emails stay out of Git (the repository is
public); Delta history is the audit log. See
[the runbook](../../docs/runbook.md#grant-or-revoke-data-access) for every statement.

```sql
-- region manager: North only, no costs
INSERT INTO prod.governance.user_access (user_email, region, can_see_cost, note, granted_at)
VALUES ('someone@example.com', 'North', false, 'Region manager North', current_timestamp());

-- store manager: store S012 only (name the columns: store_id is the last one)
INSERT INTO prod.governance.user_access
  (user_email, region, can_see_cost, note, granted_at, store_id)
VALUES ('manager@example.com', 'North', false, 'Store manager S012', current_timestamp(), 'S012');
```

## One-time setup

1. Governed tags (account level). `row_scope` needs the values `region`, `store_region` and
   `store` (an older account only has `region`: add the two, in DEV and PROD, before the
   projects that tag store tables are deployed). To create them:

   ```bash
   databricks api post /api/2.1/tag-policies --json '{"tag_key": "sensitivity", "values": [{"name": "public"}, {"name": "internal"}, {"name": "confidential"}]}'
   databricks api post /api/2.1/tag-policies --json '{"tag_key": "row_scope", "values": [{"name": "region"}, {"name": "store_region"}, {"name": "store"}]}'
   ```
2. Schema `governance` in `prod` (`scripts/bootstrap_uc.sql`) and in `dev` (`scripts/setup_dev_workspace.sh`).
3. The policies need serverless compute or Databricks Runtime 16.4+ for every reader;
   Free Edition is serverless only.

## Adding a protected column

Add a `column_tags` entry for the column in `tables.yml`. A new gold column named
`region` or `cogs…` without a tag makes the governance job fail, and the unit test
`test_every_gold_cost_and_region_column_of_sales_is_tagged` catches it before deploy. Other
sensitive columns: tag them and they are masked; no policy change needed.

## Test plan with a second account

1. Without a row in `user_access`: the *Sales & Store Performance* dashboard is empty.
2. Add `('<email>', 'North', false, …)`: only North stores; gross margin and COGS empty.
3. `UPDATE … SET can_see_cost = true`: margins appear.
4. `DELETE` the row: empty again (takes effect on the next query).
