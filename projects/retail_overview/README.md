# retail_overview

Cross-domain Retail Overview (phase 10, part A): KPIs of every division against targets, the store health
score, business alerts, recommendations and the company P&L with an online line. It reads other domains'
**gold only**; it has no bronze or silver layer and no ingestion.

## What it builds

| Object | Kind | Content |
|---|---|---|
| `gold.retail_overview_kpi_target` | gold (seed table) | KPI targets, health-score weights and alert thresholds, loaded from `src/targets/kpi_targets.yml` |
| `gold.fct_retail_overview_store_month` | gold | one row per store and month: additive KPI columns, 8 component scores, `health_score` 0-100, targets |
| `gold.fct_retail_overview_alert` | gold | store x date x rule, last 90 days: value, threshold, severity |
| `gold.fct_retail_overview_recommendation` | gold | REPLENISH, MARKDOWN_DEAD_STOCK, MARKDOWN_NEAR_EXPIRY lines (latest data) |
| `gold.fct_retail_overview_pnl_month` | gold | company P&L per month with the online channel |
| `semantic.retail_overview_{store,pnl,alert,recommendation}_metrics` | metric views | dashboard and Genie |
| `semantic.retail_overview_data_coverage` | plain view | About page rows |

New Unity Catalog objects: 5 gold tables + 4 metric views + 1 plain view = 10 (budget was 5 + 5).

## Job `retail_overview_daily`

`load_targets` -> `build_gold` -> `data_quality` and `publish_metric_views` -> `quality_checks`.
No schedule of its own: the orchestrator `retail_daily` starts it. It reads the gold of sales, inventory,
finance, crm, store_ops, scm, merchandising and forecasting, so those jobs must finish first:
core -> sales -> inventory / store_ops / crm / scm -> merchandising -> forecasting -> finance -> retail_overview_daily.
Deploy order: after finance and forecasting (`scripts/changed_projects.py`).

## Targets and health-score weights (one place)

`src/targets/kpi_targets.yml`: one row per KPI, scope and period (`default`, a year or a month; the latest
period that starts on or before the month wins). Columns: target value, direction, `status`
(`placeholder` | `agreed`), `health_weight` and `health_floor` (0 points at the floor, 100 at the target;
weights per scope and period add up to 1), and an optional alert rule with warning and critical thresholds.
**Everything is a placeholder** until the KPI owners agree it: change the value, set `status: agreed`, merge.
The job validates the file (`retail_overview/targets.py`) and replaces the table on every run.
Not replaced: targets that live in other projects (finance budget, scm and store_ops thresholds); they are
documented there and out of scope here.

## Alerts

Rules are rows of the target file (`alert_rule`): SALES_DROP_VS_LY, AVAILABILITY_DROP, UNUSUAL_VOIDS,
CASH_SHORT, QUALITY_FAILURE. `resources/alerts.yml` adds two Databricks SQL alerts (bundle resource
`alerts`, e-mail to the deployer, paused in DEV via `alert_pause_status`). They were written against the
CLI schema but not deployed here: validate them on the first DEV deploy.

## Daily flash report (manual)

The bundle `dashboards` resource has no schedule or subscription fields (CLI 1.23), so this is manual:
open the deployed dashboard -> Overview page -> Schedule -> Add schedule: daily 08:30 UTC, subscriber = the
dashboard owner, then Save. Run once after `retail_daily` is expected to have finished.

## Access (ABAC)

Money columns are tagged `sensitivity=confidential` (cost, margin, profit, stock value, cash amounts,
all P&L lines); `region` columns carry `row_scope=region`. The health score and alerts hold no money. Only
`score_gm_after_losses` is cost-derived and tagged. Store-level scope comes from the governance project.

## Approximations

Open orders by category do not exist in gold: the store's outstanding quantity is spread over its categories
in proportion to the forecast. Online contribution only deducts the estimated pick and pack cost (no courier,
packaging or marketing data) and has no last year.
