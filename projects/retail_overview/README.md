# retail_overview project

**How is the whole business doing against target, which stores need attention, and what should we order or
mark down?** KPIs of every division against targets, a store health score, business alerts, recommendations
and the company P&L with an online line. It reads other domains' **gold only**: no bronze, silver or
ingestion. Dashboard: **Retail Overview**.

## Quick start

```bash
bash scripts/bundle.sh retail_overview dev deploy
bash scripts/bundle.sh retail_overview dev run      # retail_overview_daily
bash scripts/bundle.sh retail_overview dev verify
.venv/Scripts/python -m pytest projects/retail_overview
```

Needs every other data project first (sales, inventory, finance, crm, store_ops, scm, merchandising; forecasting gold is the latest weekly run).

## Gold tables and metric views

| Object | Content |
|---|---|
| `gold.retail_overview_kpi_target` | seed table: KPI targets, health-score weights, alert thresholds, loaded from `src/targets/kpi_targets.yml` |
| `gold.fct_retail_overview_store_month` | store, month: additive KPI columns, 8 component scores, `health_score` 0-100, targets |
| `gold.fct_retail_overview_alert` | store x date x rule, last 90 days: value, threshold, severity |
| `gold.fct_retail_overview_recommendation` | REPLENISH, MARKDOWN_DEAD_STOCK, MARKDOWN_NEAR_EXPIRY lines (latest data) |
| `gold.fct_retail_overview_pnl_month` | company P&L per month with the online channel |
| `semantic.retail_overview_{store,pnl,alert,recommendation}_metrics` | metric views for the dashboard and Genie |
| `semantic.retail_overview_data_coverage` | plain view for the About page |

## Dashboard *Retail Overview*

| Page | Shows |
|---|---|
| Overview | net sales vs budget, margin after losses %, availability, shrink + scrap %, NPS, health score; KPIs against their targets |
| Store health | health score by store and month, stores below target, points per component (margin, NPS, audits, staffing), scorecard |
| Alerts | alerts and critical alerts (7 and 90 days), by signal, store and day, latest alerts |
| Recommendations | units to order, stores to replenish, markdown candidates, dead stock and near-expiry at cost, suggestions |
| P&L | total and online net sales, gross margin, store and company operating profit, company P&L table |
| About | freshness, how to read, formulas, lineage, owner |

Filters: month, region, store, month status.

## How it runs

Job `retail_overview_daily` has no schedule of its own: `retail_daily` starts it after `finance` and `crm`
([orchestration](../orchestration/README.md)). Tasks: `load_targets` → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`.

## Targets and health-score weights

One file: `src/targets/kpi_targets.yml`: one row per KPI, scope and period (`default`, a year or a month; the latest period starting on or before the month wins). Columns: target value, direction, `status` (`proposed`, `placeholder` or `agreed`), `health_weight` and `health_floor` (0 points at the floor, 100 at the target; weights per scope and period add up to 1) and an optional alert rule with warning and critical thresholds. **Every target is a data-derived proposal** (`status: proposed`, basis in the file header and in [KPI definitions](../../docs/kpi-definitions.md#proposed-business-numbers)) until the KPI owner agrees it: change the value, set `status: agreed`, merge. The job validates the file and replaces the table on every run. Targets that live in other projects (finance budget, scm and store_ops thresholds) are documented there.

## Alerts

Rules are rows of the target file (`alert_rule`): SALES_DROP_VS_LY, AVAILABILITY_DROP, UNUSUAL_VOIDS, CASH_SHORT, QUALITY_FAILURE. `resources/alerts.yml` adds two Databricks SQL alerts on `fct_retail_overview_alert`, daily 08:35 and 08:40 UTC, e-mailed to the deploying user and paused in DEV:

| Alert | Fires when |
|---|---|
| Critical business alerts | any store has a critical alert in the last two days |
| Stores with a critical sales drop | any store has a critical `SALES_DROP_VS_LY` alert in the last two days |

## Daily flash report

The bundle `dashboards` resource has no schedule or subscription field, so the flash report is a **manual dashboard subscription**: open the deployed dashboard, Overview page, **Schedule → Add schedule**: daily, subscriber = the dashboard owner, Save. Set the time after `retail_daily` is expected to have finished (it starts at 05:45 UTC; the PROD alerts run at 08:00 to 08:30 UTC).

## Access (PROD)

Money columns (cost, margin, profit, stock value, cash amounts, all P&L lines) are `confidential`. The health score and alerts hold no money, except `score_gm_after_losses`, which is cost-derived and tagged. Store-level facts use the store row scope (`store_region` + `store`, see [governance](../governance/README.md)). Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).

## Approximations

Open orders by category do not exist in gold: a store's outstanding quantity is spread over its categories in proportion to the forecast. Online contribution only deducts the estimated pick and pack cost (no courier, packaging or marketing data) and has no last year.
