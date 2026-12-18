# store_ops project

**Are stores staffed right, and do people show up?** Store labour, attendance, headcount and
staff cost from the Neon `hr` schema, set against each store's sales and traffic. Since phase 13.7
it also covers staffing by hour, store audits, safety incidents and cash control. It also owns
the **staff cost** that finance books in the P&L.

![Store operations data flow](../../docs/diagrams/store-ops-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh store_ops dev validate       # read-only check
bash scripts/bundle.sh store_ops dev deploy         # job, 8 metric views, dashboard
bash scripts/bundle.sh store_ops dev run            # run store_ops_daily once
bash scripts/bundle.sh store_ops dev verify         # every dashboard query + governance
.venv/Scripts/python -m pytest projects/store_ops
```

Run `core` and `sales` first: store_ops reads core's `dim_store` and `dim_dc` and the sales facts `fct_sales_store_day`, `fct_sales_store_hour` and `fct_sales_void_cashier_day`.
Run `store_ops` before `finance`.

## What runs

**Job `store_ops_daily`**: run by `retail_daily` after `sales_daily`, before `finance_daily` (own 06:20
schedule paused). Failures email the deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Layer | Tables | How they are written |
|---|---|---|
| bronze | `store_ops_employees`, `store_ops_shifts` | update by `updated_at`, merged on the key |
| bronze | `store_ops_trainings` | append by `created_at` (insert-only) |
| bronze (13.7) | `store_ops_store_audits`, `store_ops_safety_incidents` (hr), `store_ops_cash_counts` (**pos** schema) | append by `created_at` (insert-only) |
| silver | same 6 names | merge on keys; rows that break a rule go to `ops.quarantine`; **no names, e-mail or phone** |
| gold | `fct_store_ops_shift_day` | replace; store × role × day (zero-filled): shifts, hours, absence, lateness, overtime, labour cost, last year (`*_py`) |
| gold | `fct_store_ops_labour_location_day` | replace; store × day: labour hours and cost next to net sales, receipts, units and traffic from `fct_sales_store_day` |
| gold | `fct_store_ops_headcount_month` | replace; store × month: average headcount, joiners, leavers, trainings |
| gold (13.7) | `fct_store_ops_staffing_hour` | replace; store × day × trading hour: scheduled, present and required staff hours, under / overstaffed flags (no last year) |
| gold (13.7) | `fct_store_ops_audit_month` | replace; store × audit type × month (one row per audit), with last year |
| gold (13.7) | `fct_store_ops_safety_month`, `fct_store_ops_safety_type_month` | replace; store or DC × month (zero-filled, with store hours worked, last year); and × incident type × severity |
| gold (13.7) | `fct_store_ops_cash_cashier_month` | replace; store × cashier id × month: cash counts, short and balanced counts, over/short (confidential) and the cashier's voids |
| semantic | `store_ops_shift_metrics`, `store_ops_staffing_metrics`, `store_ops_headcount_metrics` | all KPI formulas |
| semantic (13.7) | `store_ops_staffing_hour_metrics`, `store_ops_audit_metrics`, `store_ops_safety_metrics`, `store_ops_safety_mix_metrics`, `store_ops_cash_metrics` | all KPI formulas |

The source has no `is_deleted`: a leaver keeps their `hr.employees` row with `left_at`. DC staff
are in the same tables; they are joined out here (DC labour comes from the `scm` project).

**Checks that stop the job (`quality_checks`):** every gold fact is not empty; shifts, missed
shifts, worked hours and labour cost add up to silver; the store-day fact carries every hour and
dollar of the role fact and the sales fact's net sales; joiners and leavers add up to silver.
Phase 13.7 adds: audits, incidents, lost-time hours and cash counts add up to silver; hours worked
next to the incidents equal the shift fact; the cashier fact carries every void of the sales fact;
receipts per hour equal the sales hour fact, required staff hours follow the standard and
scheduled staff hours never exceed the planned shift hours.

`pos.cash_counts` is in the `pos` schema (the sales project's source schema). store_ops owns the
cash KPIs, so its `sources.yml` reads it with a per-table `schema: pos`; sales does not ingest it.
DEV reads the three new sources from Neon until they are in PROD bronze.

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
| Staffing by hour | understaffed and overstaffed hours, coverage, staff per trading hour, receipts per staff hour, sales per FTE; heatmaps by hour × weekday and hour × store, scorecard |
| Audits & safety | audit score, failed items, audits below 80, incident rate, lost-time hours, near-miss share; severity and type mix, audit and safety scorecards |
| Cash control | counts that balance, short counts, cash over/short, repeated shorts, voids per cashier day; shorts against voids by store, cashier scorecard |
| About | freshness, how to read, KPI formulas, lineage, owner |
| Filters | month (last 3 complete months), region, store, month status (*Closed month*) |

## KPIs

Definitions: [KPI definitions](../../docs/kpi-definitions.md#store-operations-and-hr-kpis-store_ops-project)
and [KPI catalog](../../docs/kpi-catalog.md). Every ratio is a ratio of sums. Targets are
placeholders from the catalog: schedule adherence 95 %, absenteeism 3 %, audit score 80, counts
that balance 95 %, understaffed hours 10 %, 1.5 receipts per staff hour.

## Access (PROD)

* `region` on every fact limits rows to your regions.
* `labour_cost` and `hourly_rate` (each with `_py`) are **confidential**: empty without cost
  access. Hours, shifts and headcounts stay visible.
* **Cash amounts** (`cash_expected`, `cash_counted`, `cash_difference`, `cash_abs_difference`,
  `cash_short_amount`, `cash_over_amount`) are confidential; counts and voids stay visible.
  Cashiers appear as pseudonymous employee ids, never by name.
* Safety rows of a DC have no region, so a region-restricted user sees store incidents only.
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
* **Staffing by hour (13.7):** required staff hours = the larger of 1 and receipts ÷ 1.5. Both
  numbers are placeholder standards (also in `catalog/kpis.yml`). Only the trading hours of the
  sales hour fact are compared; opening and closing work is not. A shift is split by clock
  hour. Understaffed = scheduled below required; overstaffed = above 1.5 × required.
* **Sales per FTE:** net sales ÷ (labour hours ÷ 173.33), the sales of one full-time month
  (40 hours a week), so a part month and a full month compare.
* **Audits:** one audit per store, type and month; the average weighs every audit equally.
* **Incident rate:** store incidents × 200,000 ÷ hours worked by store staff. DC incidents are
  counted, but DC hours are in scm and not read here, so DCs have no rate.
* **Cash control:** a count balances within $1; short = $1 or more under. Repeated shorts =
  3 or more short counts by one cashier in a month (placeholder). The shorts-voids correlation is
  `CORR` over cashier-months, an indication and not proof.
