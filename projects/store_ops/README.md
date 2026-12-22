# store_ops project

**Are stores staffed right, and do people show up?** Store labour, attendance, headcount, staffing by hour,
audits, safety incidents and cash control from the Neon `hr` schema, set against sales and traffic. It also
owns the **staff cost** that finance books in the P&L. Dashboard: **Store Operations**.

![Store operations data flow](../../docs/diagrams/store-ops-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh store_ops dev deploy
bash scripts/bundle.sh store_ops dev run      # store_ops_daily
bash scripts/bundle.sh store_ops dev verify
.venv/Scripts/python -m pytest projects/store_ops
```

Needs `core` and `sales` first (`dim_store`, `dim_dc`, `fct_sales_store_day`, `fct_sales_store_hour`, `fct_sales_void_cashier_day`). Run before `finance`.

## Sources (Neon into bronze `store_ops_*`)

| Table | Load |
|---|---|
| `hr.employees`, `hr.shifts` | update by `updated_at`, merged on the key |
| `hr.trainings`, `hr.store_audits`, `hr.safety_incidents` | append by `created_at` |
| `pos.cash_counts` (per-table `schema: pos` override; sales does not ingest it) | append by `created_at` |

Silver: the same six, with **no names, e-mail or phone**. DC staff are in the same tables and are joined out here (DC labour is in scm).

## Gold tables

| Table | Grain |
|---|---|
| `fct_store_ops_shift_day` | store, role, day: shifts, hours, absence, lateness, overtime, labour cost, `*_py` |
| `fct_store_ops_labour_location_day` | store, day: labour hours and cost next to net sales, receipts, units, traffic |
| `fct_store_ops_headcount_month` | store, month: headcount, joiners, leavers, trainings |
| `fct_store_ops_staffing_hour` | store, day, trading hour: scheduled, present and required staff hours |
| `fct_store_ops_audit_month` | store, audit type, month |
| `fct_store_ops_safety_month`, `fct_store_ops_safety_type_month` | store or DC, month (and incident type, severity) |
| `fct_store_ops_cash_cashier_month` | store, cashier id, month: counts, over/short, the cashier's voids |

## Metric views (`semantic`)

`store_ops_shift_metrics`, `store_ops_staffing_metrics`, `store_ops_headcount_metrics`,
`store_ops_staffing_hour_metrics`, `store_ops_audit_metrics`, `store_ops_safety_metrics`,
`store_ops_safety_mix_metrics`, `store_ops_cash_metrics`. Formulas:
[KPI definitions](../../docs/kpi-definitions.md#store-operations-and-hr-kpis-store_ops-project). Targets are
placeholders from the catalog (schedule adherence 95 %, absenteeism 3 %, audit score 80, counts that balance
95 %, understaffed hours 10 %, 1.2 receipts per staff hour).

## Dashboard *Store Operations*

| Page | Shows |
|---|---|
| Labour & staffing | labour hours, sales per labour hour, labour cost %, visitors per labour hour, scorecard |
| Attendance & schedule | schedule adherence, absenteeism, overtime, late arrivals, role heatmap |
| People | headcount, joiners, leavers, turnover, trainings |
| Staffing by hour | understaffed and overstaffed hours, coverage, receipts per staff hour, sales per FTE |
| Audits & safety | audit score, failed items, incident rate, lost-time hours, severity and type mix |
| Cash control | counts that balance, short counts, cash over/short, repeated shorts, voids per cashier day |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month, region, store, month status.

## How it runs

Job `store_ops_daily`, run by `retail_daily` after `sales` and before `finance`: `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` + `publish_metric_views` → `quality_checks`.

**Checks that stop the job:** every fact is not empty; shifts, hours and labour cost add up to silver; the store-day fact carries every hour and dollar of the role fact and the sales fact's net sales; joiners and leavers, audits, incidents, lost-time hours and cash counts add up to silver; incident hours equal the shift fact; the cashier fact carries every void of the sales fact; receipts per hour equal the sales hour fact; scheduled staff hours never exceed planned shift hours.

## Staff cost and finance

`labour_cost` = (hours worked + 0.5 x overtime) x hourly rate. Finance takes staff cost from `fct_store_ops_labour_location_day` and leaves the simulator's `STAFF` rows out of its P&L; it reconciles both per store and month ([finance](../finance/README.md)).

## Design notes

* Schedule adherence counts the part of a worked shift inside its planned window (late start lowers it, overtime does not raise it; absent and sick count 0). Absenteeism = absent + sick shifts.
* Headcount is the average over the days of each month; turnover is annualised (leavers x 12 / the sum of monthly average headcounts). The source has no training hours (KPI: trainings per employee) and no rate history.
* Net sales, receipts and traffic use the `STORE` channel only.
* **Staffing by hour:** required staff hours = the larger of 1 and receipts / 1.2 (proposed standards, awaiting business sign-off); only trading hours of the sales hour fact are compared. Understaffed = scheduled below required; overstaffed = above 1.5 x required.
* **Sales per FTE** = net sales / (labour hours / 173.33), the sales of one full-time month.
* **Incident rate** = store incidents x 200,000 / hours worked by store staff; DC incidents are counted but have no hours here.
* **Cash control:** a count balances within $1; repeated shorts = 3 or more short counts by one cashier in a month (placeholder). The shorts-voids correlation is an indication, not proof.

## Access (PROD)

`region` limits rows (safety rows of a DC have none). `labour_cost`, `hourly_rate` and the cash amounts (`cash_expected`, `cash_counted`, `cash_difference`, ...) and their `*_py` are **confidential**; hours, shifts, counts and headcounts stay visible. Cashiers appear as pseudonymous ids. Personal data exists only in bronze, which business users cannot read. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
