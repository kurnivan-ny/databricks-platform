# finance project

**Do stores make money, and are we on budget?** Store profit and loss per store and month:
net sales vs budget, gross margin, operating expenses and operating profit.

![Business projects](../../docs/diagrams/business-projects.svg)

## Quick start

```bash
bash scripts/bundle.sh finance dev deploy   # job, metric view, dashboard
bash scripts/bundle.sh finance dev run      # run finance_daily once
bash scripts/bundle.sh finance dev verify   # every dashboard query + governance
.venv/Scripts/python -m pytest projects/finance
```

Needs the `core` and `sales` jobs first: finance reads revenue and COGS from `gold.fct_sales_store_month` and store attributes from `gold.dim_store`.

## What runs

**Job `finance_daily`**: 06:45 UTC (after `core` and `sales_daily`; paused in DEV). Failures email the
deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Layer | Table | How it is written |
|---|---|---|
| bronze | `finance_store_expenses` | update by `updated_at` (store, month, category); the current month accrues |
| bronze | `finance_sales_budget` | update by `updated_at` (store, month) |
| silver | same two tables | merge on keys |
| gold | `fct_finance_store_month` | replace: one P&L row per store and month (keys, measures, `region`), reads `fct_sales_store_month`, with last year (`*_py`); store name and city come from core's `dim_store` via a metric-view join |
| semantic | metric view `finance_metrics` | all KPI formulas |

**Checks that stop the job:** finance net sales = sales net sales; operating expenses = expenses
booked in the source.

## Dashboard *Finance*

Same layout as *Sales & Store Performance*; see the [dashboard guide](../../docs/dashboards.md).

| Page | Shows |
|---|---|
| Profit & loss | 6 KPI cards (vs last year; *Net sales vs budget* vs budget), net sales vs LY vs budget, margin trend, profit by region, margin heatmap, profit movers, budget gap, net sales and margin by store, P&L scorecard |
| Costs | 6 cost cards vs LY, opex trend and mix, sales vs cost ratio, opex % and staff % by store, opex by store (CY vs LY), cost scorecard |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month (last 3 complete months), region, store, month status (*Closed month*).

## KPIs

| KPI | Formula |
|---|---|
| Budget attainment | net sales of budgeted months ÷ budget (budget = last year's month × 1.05) |
| Gross margin % | (net sales − COGS) ÷ net sales |
| Opex % | (rent + staff + utilities + marketing) ÷ net sales |
| Operating profit | gross margin − operating expenses |
| Operating margin % | operating profit ÷ net sales |

Every KPI also has a last-year version (`*_py`) and a change (`*_yoy`, or `*_yoy_pts` for
percentages).

## Access (PROD)

`region` limits rows to your regions. COGS, expenses, margin and profit (also their `_py`
columns) are **confidential**: empty without cost access. Sales and budget stay visible.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
