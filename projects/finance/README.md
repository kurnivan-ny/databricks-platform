# finance project

**Do stores make money, and are we on budget?** Store and company profit and loss, budget variance, capex
payback, a rolling forecast and working capital, from the Neon `finance` schema and the gold tables of other
domains. Dashboard: **Finance**.

![Business projects](../../docs/diagrams/business-projects.svg)

## Quick start

```bash
bash scripts/bundle.sh finance dev deploy
bash scripts/bundle.sh finance dev run      # finance_daily
bash scripts/bundle.sh finance dev verify
.venv/Scripts/python -m pytest projects/finance
```

Needs `core`, `sales`, `store_ops`, `inventory`, `scm` and `merchandising` first (finance reads gold only).

## Sources (Neon `finance` into bronze `finance_*`)

| Table | Load |
|---|---|
| `store_expenses`, `sales_budget` | update by `updated_at`; the current month accrues |
| `opex_budget`, `store_capex`, `depreciation` | append by `created_at` |

## Reads from other domains (gold)

| From | Table | Used for |
|---|---|---|
| sales | `fct_sales_store_month`, `fct_sales_giftcard_day` | net sales, COGS, selling area; gift card liability |
| store_ops | `fct_store_ops_labour_location_day` | staff cost |
| inventory | `fct_inventory_loss_day`, `fct_inventory_dc_stock_day`, `fct_inventory_health_day` | shrink, damage, scrap; month-end stock |
| merchandising | `fct_merchandising_supplier_claim` | rafaksi received |
| scm | `fct_scm_productivity_day` | DC labour cost |

## Gold tables

| Table | Grain |
|---|---|
| `fct_finance_store_month` | store, month: full P&L with `*_py`, losses, depreciation, capex spend |
| `fct_finance_company_month` | month: store P&L rolled up, pre-opening losses, DC scrap, rafaksi received, DC labour, company profit (no region; all confidential) |
| `fct_finance_opex_budget_month` | store, month, category: budget vs actual |
| `fct_finance_store_payback` | store: capex to date, EBITDA of the last 12 months, payback |
| `fct_finance_forecast_month` | store, month: 3-month run-rate forecast, actual, budget |
| `fct_finance_working_capital_month` | month: month-end stock by purchase type, gift card liability, COGS |

## Metric views (`semantic`)

`finance_metrics`, `finance_company_metrics`, `finance_budget_metrics`, `finance_capex_metrics`,
`finance_forecast_metrics`, `finance_working_capital_metrics`. Formulas:
[KPI definitions](../../docs/kpi-definitions.md#finance-kpis-finance-project-phase-138).

## Dashboard *Finance*

| Page | Shows |
|---|---|
| Profit & loss | net sales vs last year and budget, margin trend, profit by region, movers, P&L scorecard, losses by type |
| Costs | opex trend and mix, opex % and staff % by store, cost scorecard |
| Company P&L | store profit to company profit: DC scrap, rafaksi received (region and store filters do not apply) |
| Four-wall & EBITDA | EBITDA, margin, depreciation, EBIT, occupancy %, breakeven cushion, capex payback |
| Budget variance | opex vs budget by category and store, rolling sales forecast vs budget |
| Working capital | DIO, owned-stock DIO, consignment share, cash conversion cycle (placeholder), gift card liability (company level) |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month, region, store, month status.

## How it runs

Job `finance_daily`, run by `retail_daily` after `merchandising` and `store_ops`:
`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` + `publish_metric_views` → `quality_checks`.

**Checks that stop the job:** finance net sales = sales net sales; operating expenses = booked rent, utilities and marketing plus staff cost; staff cost = store_ops labour cost = the booked `STAFF` expense (0.05 tolerance for rounding); P&L shrink, damage and scrap = the inventory fact; company DC scrap, rafaksi received and losses = their source facts; company totals = store P&L sums.

## Design notes

* **Staff cost** comes from store_ops (hours worked + 0.5 x overtime, times the hourly rate). The simulator also writes a `STAFF` row per store and month; finance keeps it in silver but leaves it out of the P&L so staff is not counted twice.
* **Inventory losses** (shrink, damage, scrap) are write-offs, not in sales COGS. `gross_margin` and `operating_profit` keep their meaning; the `*_after_losses` measures subtract `inventory_loss_cost`.
* **Company operating profit** = store operating profit (after losses) - pre-opening losses (stock that expired before a store traded) - DC scrap + rafaksi received. The online channel joins the company P&L in [retail_overview](../retail_overview/README.md).
* **EBITDA = four-wall profit**: the P&L has no depreciation and no head-office allocation. Breakeven treats every expense line as fixed (an approximation).
* **Placeholders:** the forecast is a 3-month run rate (the forecasting project works in weekly units); days payable are 30 (no supplier payables in the data); payback needs 12 months of history. A margin split by purchase type could not be built (sales gold has no purchase type).
* Budget attainment compares with a budget of last year's month x 1.05.

## Access (PROD)

`region` limits rows. COGS, expenses (staff included), margin, profit, inventory losses and every company P&L value (and `*_py`) are **confidential**; net sales and budget stay visible. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
