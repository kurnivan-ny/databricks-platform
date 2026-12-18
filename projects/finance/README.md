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

Needs the `core`, `sales`, `store_ops`, `inventory` and `merchandising` jobs first: finance reads revenue and COGS from `gold.fct_sales_store_month`, staff cost from `gold.fct_store_ops_labour_location_day`, inventory losses from `gold.fct_inventory_loss_day` and `fct_inventory_dc_stock_day`, rafaksi received from `gold.fct_merchandising_supplier_claim` and store attributes from `gold.dim_store`.

## What runs

**Job `finance_daily`**: 07:10 UTC (after `core`, `sales_daily`, `store_ops_daily`, `inventory_daily` and `merchandising_daily`, the last at 06:50; paused in DEV). Failures email the
deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Layer | Table | How it is written |
|---|---|---|
| bronze | `finance_store_expenses` | update by `updated_at` (store, month, category); the current month accrues |
| bronze | `finance_sales_budget` | update by `updated_at` (store, month) |
| silver | same two tables | merge on keys |
| gold | `fct_finance_store_month` | replace: one P&L row per store and month (keys, measures, `region`), reads `fct_sales_store_month` and `fct_store_ops_labour_location_day`, with last year (`*_py`); store name and city come from core's `dim_store` via a metric-view join |
| gold | `fct_finance_company_month` | replace: one company row per month - the store P&L rolled up, pre-opening store losses, DC scrap, rafaksi received and the company operating profit (no region; all values confidential) |
| bronze / silver | `finance_opex_budget`, `finance_store_capex`, `finance_depreciation` (phase 13.8) | insert-only: append by `created_at`; silver merge on keys |
| gold | `fct_finance_opex_budget_month`, `fct_finance_store_payback`, `fct_finance_forecast_month`, `fct_finance_working_capital_month` (phase 13.8) | replace; budget vs actual per category, capex payback per store, 3-month run-rate forecast vs budget, month-end stock / gift card liability / DIO inputs (see below) |
| semantic | metric views `finance_metrics`, `finance_company_metrics`, `finance_budget_metrics`, `finance_capex_metrics`, `finance_forecast_metrics`, `finance_working_capital_metrics` | all KPI formulas |

**Checks that stop the job:** finance net sales = sales net sales; operating expenses = booked
rent, utilities and marketing plus the staff cost; staff cost = store_ops labour cost; store_ops
labour cost = the booked STAFF expense; P&L shrink, damage and scrap = the inventory fact; company DC scrap, rafaksi received and losses = their source facts, and company totals = the store P&L sums.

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

## Inventory losses, DC scrap and rafaksi (since phase 12.4)

- **Store losses** (shrink, damage, scrap = expired goods thrown away) come from `fct_inventory_loss_day`,
  at cost. They are write-offs of stock bought but never sold, so they are **not** in sales COGS.
  `gross_margin` and `operating_profit` keep their meaning (before losses); `gross_margin_after_losses`
  and `operating_profit_after_losses` subtract `inventory_loss_cost` (retail convention: losses are cost of goods).
  Last year is the inventory fact's own (same weekday, 364 days earlier), so it compares like with like.
- **Company P&L** (`fct_finance_company_month`): store operating profit (after losses) − pre-opening
  losses − DC scrap + **rafaksi received** = company operating profit. Rafaksi received is the supplier
  money that arrived: `settled_amount` of `fct_merchandising_supplier_claim` by `settled_month`.
  Pre-opening losses are stock of a store that expired in a month before it traded (no sales, so no store
  P&L row); they are booked here so no loss is dropped. Budget stays per store; the online channel joins
  the company P&L in phase 10.

## Four-wall, budget and working capital (since phase 13.8)

- **EBITDA = four-wall profit.** The P&L has no depreciation and no head-office allocation, so `operating_profit_after_losses`
  is the profit before depreciation; `depreciation` (straight line from `finance.depreciation`) gives EBIT = EBITDA - depreciation.
- **Occupancy** = rent + utilities. **Breakeven sales** = operating expenses / gross margin after losses % (every expense line fixed: an approximation).
- **Payback** = capex to date / EBITDA of the last 12 closed months, only with 12 months of history; younger stores show a placeholder status.
- **Budget variance**: `finance.opex_budget` against the P&L expenses per category (staff = store_ops labour cost).
- **Rolling forecast**: 3-month run rate of net sales (placeholder method; the forecasting project works in weekly units, not store money).
- **Working capital**: DIO from month-end stock at cost (inventory gold) and COGS; gift card liability from sales gold; the cash conversion cycle uses **30 payable days as a placeholder** (no supplier payables in the data).
- **Supply chain**: DC labour cost from scm gold (`fct_scm_productivity_day`) and the profit after it. Transport has no cost data. Margin split by purchase type is not possible: sales and merchandising gold carry no purchase type (stock and cost of sales are split).
- The job now also needs `scm_daily` (06:40) and `sales_daily` (06:00) first; the schedule (07:10) is unchanged.

## Dashboard *Finance*

Same layout as *Sales & Store Performance*; see the [dashboard guide](../../docs/dashboards.md).

| Page | Shows |
|---|---|
| Profit & loss | 6 KPI cards (vs last year; *Net sales vs budget* vs budget), net sales vs LY vs budget, margin trend, profit by region, margin heatmap, profit movers, budget gap, net sales and margin by store, P&L scorecard (with inventory losses and profit after losses), losses by type, losses % of sales by store |
| Costs | 6 cost cards vs LY, opex trend and mix, sales vs cost ratio, opex % and staff % by store, opex by store (CY vs LY), cost scorecard |
| Company P&L | 6 cards (store profit, DC scrap, rafaksi received, company profit, margin, rafaksi %), company profit vs LY, margin, rafaksi and DC scrap vs LY, month table from store profit to company profit (region and store filters do not apply) |
| Four-wall & EBITDA | 6 cards (EBITDA, margin, depreciation, EBIT, occupancy %, sales above breakeven), EBITDA vs LY, occupancy trend, four-wall profit and breakeven cushion by store, store ranking, capex payback table |
| Budget variance | 6 cards (opex, rent, staff, utilities, marketing vs budget; variance), budget trend and variance, variance by category and store, rolling sales forecast vs budget and accuracy, variance and forecast tables |
| Working capital | 6 cards (DIO, owned DIO, inventory value, consignment share, cash conversion cycle (placeholder DPO), gift card liability), DIO and stock trends, month table (company level) |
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
| Inventory losses | shrink + damage + scrap at cost (not in COGS) |
| Gross margin / operating profit after losses | gross margin / operating profit − inventory losses |
| Company operating profit | store operating profit (after losses) − pre-opening losses − DC scrap + rafaksi received |

Every KPI also has a last-year version (`*_py`) and a change (`*_yoy`, or `*_yoy_pts` for
percentages).

## Access (PROD)

`region` limits rows to your regions. Inventory losses, the *after losses* lines and every value of the company P&L (no region column, so no row filter) are confidential too. COGS, expenses (staff cost included), margin and profit (also their `_py`
columns) are **confidential**: empty without cost access. Sales and budget stay visible.
How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
