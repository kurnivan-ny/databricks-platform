# store_ops project

**Are stores staffed right, and do people show up?** Store labour, attendance, headcount and
staff cost from the Neon `hr` schema, set against each store's sales and traffic. It also owns
the **staff cost** that finance books in the P&L.

![Store operations data flow](../../docs/diagrams/store-ops-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh store_ops dev validate       # read-only check
bash scripts/bundle.sh store_ops dev deploy         # job, 3 metric views, dashboard
bash scripts/bundle.sh store_ops dev run            # run store_ops_daily once
bash scripts/bundle.sh store_ops dev verify         # every dashboard query + governance
.venv/Scripts/python -m pytest projects/store_ops
```

Run `core` and `sales` first: store_ops reads core's `dim_store` and sales' `fct_sales_store_day`.
Run `store_ops` before `finance`.

## What runs

**Job `store_ops_daily`**: 06:20 UTC (after `core` and `sales_daily`, before `finance` at 06:45;
paused in DEV). Failures email the deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Layer | Tables | How they are written |
|---|---|---|
| bronze | `store_ops_employees`, `store_ops_shifts` | update by `updated_at`, merged on the key |
| bronze | `store_ops_trainings` | append by `created_at` (insert-only) |
| silver | same 3 names | merge on keys; rows that break a rule go to `<table>_quarantine`; **no names, e-mail or phone** |
| gold | `fct_store_ops_shift_day` | replace; store × role × day (zero-filled): shifts, hours, absence, lateness, overtime, labour cost, last year (`*_py`) |
| gold | `fct_store_ops_labour_location_day` | replace; store × day: labour hours and cost next to net sales, receipts, units and traffic from `fct_sales_store_day` |
| gold | `fct_store_ops_headcount_month` | replace; store × month: average headcount, joiners, leavers, trainings |
| semantic | `store_ops_shift_metrics`, `store_ops_staffing_metrics`, `store_ops_headcount_metrics` | all KPI formulas |

The source has no `is_deleted`: a leaver keeps their `hr.employees` row with `left_at`. DC staff
are in the same tables; they are joined out here (DC labour comes from the `scm` project).

**Checks that stop the job (`quality_checks`):** every gold fact is not empty; shifts, missed
shifts, worked hours and labour cost add up to silver; the store-day fact carries every hour and
dollar of the role fact and the sales fact's net sales; joiners and leavers add up to silver.

## Staff cost and finance

`labour_cost` = (hours worked + 0.5 × overtime hours) × hourly rate. The simulator derives the
`STAFF` rows of `finance.store_expenses` from the same shifts. **Finance takes staff cost from
`fct_store_ops_labour_location_day` and leaves the `STAFF` rows out of its P&L**, so staff is not
counted twice. Finance's `quality_checks` compare both per store and month (rounding only, 0.05
tolerance). Details in the [finance README](../finance/README.md#staff-cost-since-phase-7).

## Dashboard *Store Operations*

Same design as *Sales & Store Performance* ([dashboard guide](../../docs/dashboards.md)).

| Page | Shows |
|---|---|
| Labour & staffing | labour hours, sales per labour hour, labour cost % of sales, labour cost, visitors per labour hour, conversion vs last year; trends, staffing-vs-conversion scatter, movers, scorecard |
| Attendance & schedule | schedule adherence, absenteeism, overtime, late arrivals, missed shifts, scheduled hours; trends, role and store × role heatmap, movers, scorecard |
| People | headcount, joiners, leavers, staff turnover, trainings; trends, leavers by month, turnover and headcount by store, scorecard |
| About | freshness, how to read, KPI formulas, lineage, owner |
| Filters | month (last 3 complete months), region, store, month status (*Closed month*) |

## KPIs

Definitions: [KPI definitions](../../docs/kpi-definitions.md#store-operations-and-hr-kpis-store_ops-project)
and [KPI catalog](../../docs/kpi-catalog.md). Every ratio is a ratio of sums. Targets are
placeholders from the catalog: schedule adherence 95 %, absenteeism 3 %.

## Access (PROD)

* `region` on every fact limits rows to your regions.
* `labour_cost` and `hourly_rate` (each with `_py`) are **confidential**: empty without cost
  access. Hours, shifts and headcounts stay visible.
* **Personal data** (`full_name`, `email`, `phone`) is only in the bronze copy of `hr.employees`,
  which business users cannot read. Silver and gold carry employee IDs, role and store only; gold
  has no employee level at all.

How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).

## Assumptions to know

* **Schedule adherence** counts the part of a worked shift inside its planned window, so a late
  start lowers it and overtime does not raise it. Absent and sick shifts count as zero.
* **Absenteeism** = absent plus sick shifts; there is no leave type in the source.
* **Headcount** is the average over the days of each month, averaged over the months selected (not
  the period-end count). **Staff turnover** is annualised: leavers × 12 ÷ the sum of the monthly
  average headcounts.
* The source has **no training hours**, so the KPI is trainings completed per employee.
* The hourly rate is the employee's current rate; the source keeps no rate history.
* Net sales, receipts and traffic next to labour use the `STORE` channel only (online orders have
  no staff or door counter).
