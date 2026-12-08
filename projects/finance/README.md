# finance project

Store profit and loss: net sales against budget, gross margin, operating expenses and
operating profit per store and month. Revenue and COGS come from the sales project; expenses
and budgets from the back-office `finance` schema the Neon simulator keeps.

* **Bundle:** `finance`, targets `dev` (catalog `dev`, bronze = frozen copy of PROD; tables
  PROD does not have yet are read from Neon) and `prod` (catalog `prod`, ingests from Neon).
* **Job `finance_daily`** (`[dev] …` in dev): daily 06:45 UTC, after `sales_daily`, paused in
  dev. `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
  `publish_metric_views` → `quality_checks` (revenue = sales project, operating expenses =
  booked expenses). Failures email the deploying user.
* **Dashboard `Finance`**: page *Finance* (filters month, region; KPI cards, net sales vs
  budget and operating profit per month, operating margin by store, store P&L table) and
  *About*.

| Layer | Tables | Write mode |
|---|---|---|
| bronze | `finance_store_expenses` | **update** by `updated_at`, merged on store, month and category (the current month accrues) |
| bronze | `finance_sales_budget` | **update** by `updated_at`, merged on store and month |
| silver | `finance_store_expenses`, `finance_sales_budget` | merge on keys |
| gold | `finance_store_monthly` | replace: store P&L per month |
| gold | metric view `finance_metrics` | `CREATE OR REPLACE VIEW … WITH METRICS` |

**Depends on sales:** gold reads `gold.sales_store_monthly` (net sales, COGS, store
attributes), so finance revenue always equals sales revenue (checked every run); the DQ
rules check stores against `silver.sales_stores`.

**KPIs** (metric view):

| KPI | Definition |
|---|---|
| Budget attainment | net sales of budgeted months ÷ budget (budget = last year's net sales of the month × 1.05) |
| Gross margin % | (net sales − COGS) ÷ net sales |
| Operating expenses % | (rent + staff + utilities + marketing) ÷ net sales |
| Operating profit | gross margin − operating expenses |
| Operating margin % | operating profit ÷ net sales |
| Rent per m² | rent ÷ selling area, per month |

The current month is month-to-date: sales, expenses and attainment are still growing; the
dimension `month_status` tells closed months from the running one.

**Access (ABAC):** `region` is tagged `row_scope = region`; COGS, every expense column,
gross margin and operating profit are tagged `sensitivity = confidential`, so PROD users see
only their regions and the cost side only with cost access (sales and budget stay visible).

Run the tests with `pytest projects/finance`.
