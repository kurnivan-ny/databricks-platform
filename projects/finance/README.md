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

Needs the `core`, `sales` and `store_ops` jobs first: finance reads revenue and COGS from `gold.fct_sales_store_month`, staff cost from `gold.fct_store_ops_labour_location_day` and store attributes from `gold.dim_store`.

## What runs

**Job `finance_daily`**: 06:45 UTC (after `core`, `sales_daily` and `store_ops_daily`, which runs at 06:20; paused in DEV). Failures email the
deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Layer | Table | How it is written |
|---|---|---|
| bronze | `finance_store_expenses` | update by `updated_at` (store, month, category); the current month accrues |
| bronze | `finance_sales_budget` | update by `updated_at` (store, month) |
| silver | same two tables | merge on keys |
| gold | `fct_finance_store_month` | replace: one P&L row per store and month (keys, measures, `region`), reads `fct_sales_store_month` and `fct_store_ops_labour_location_day`, with last year (`*_py`); store name and city come from core's `dim_store` via a metric-view join |
| semantic | metric view `finance_metrics` | all KPI formulas |

**Checks that stop the job:** finance net sales = sales net sales; operating expenses = booked
rent, utilities and marketing plus the staff cost; staff cost = store_ops labour cost; store_ops
labour cost = the booked STAFF expense.

## Staff cost (since phase 7)

Staff cost comes from the **store_ops** project: the monthly sum of `labour_cost` in
`fct_store_ops_labour_location_day` (hours worked + 0.5 × overtime hours, times the hourly rate,
from `hr.shifts`). The simulator still writes a `STAFF` row per store and month to
`finance.store_expenses`, derived from the same shifts; finance **keeps it in silver but leaves it
out of the P&L**, so staff is not counted twice. Simulator and source did not change.

The reconciliation `store_ops_labour_equals_source_staff_expense` compares both per store and
month (all months, including the running one). They differ only by rounding: the simulator
rounds each shift's cost to 4 decimals and the month to cents, store_ops rounds the month once.
The worst case is about 0.03 per store-month (usually below 0.002), so the check allows 0.05; a
missing, extra or mispriced shift is dollars and fails it. If a real accounting `STAFF` expense
replaces the simulated row later, this check becomes the payroll-to-shift reconciliation.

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

`region` limits rows to your regions. COGS, expenses (staff cost included), margin and profit (also their `_py`
columns) are **confidential**: empty without cost access. Sales and budget stay visible.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
