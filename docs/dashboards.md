# Dashboard guide

How to read the three business dashboards, and how to change them. Five minutes.

![Business projects](diagrams/business-projects.svg)

| Dashboard | Answers | Pages |
|---|---|---|
| **Sales & Store Performance** (`sales`) | How much do we sell, and which stores convert visitors? | Sales · Store performance · About |
| **Inventory** (`inventory`) | Do we have the right stock, or too much or too little? | Stock · Products & replenishment · About |
| **Finance** (`finance`) | Do stores make money, and are we on budget? | Profit & loss · Costs · About |

In DEV the names start with `[dev] `. The *Platform Ops* dashboard (ingestion, data quality,
access) is for the platform team; see [Platform Ops](../projects/platform_ops/README.md).

## Read a page

![Dashboard anatomy](diagrams/dashboard-anatomy.svg)

1. **Set the filters first.** They sit in the *Filters* panel and apply to every page.
2. **KPI cards:** big number = selected months; below it last year (or budget); the change %
   is green when it is good and red when it is bad. For costs, opex % and stockout rate lower
   is better, so the colours flip. Grey means neutral (more stock is not good or bad).
3. **Trends:** blue is this year, grey is last year.
4. **Breakdowns:** by region, store, category or product, to find *where* a change comes from.
5. **Scorecard:** one row per store or product, to find *who*.
6. **About:** data freshness, how to read the page, KPI formulas, lineage and owner.

## Filters

| Filter | Default | Note |
|---|---|---|
| Month | last 3 complete months | always has last-year data, so growth is fair |
| Region, Store | all | in PROD you only see the regions you have access to |
| Category | all | Inventory only (Sales has *Store type*) |
| Month status | *Closed month* | Inventory and Finance; add *Month to date* to see the running month |

**Why "Closed month"?** The running month is not finished: sales, costs and deliveries are
still coming in, so trend lines would drop at the end. *Stock on hand* and *Stock value*
always show the latest day and ignore the month filters.

## Good to know

* **Numbers agree everywhere.** Every KPI comes from a metric view (`sales_store_metrics`, `sales_category_metrics`,
  `inventory_metrics`, `finance_metrics`), the same formula for dashboards, SQL and Genie.
  Formulas: [KPI definitions](kpi-definitions.md) and each project README.
* **Finance revenue = Sales revenue.** Finance reads net sales and COGS from the sales project,
  and a check fails the job if they differ.
* **Hidden values in PROD.** Cost columns (COGS, expenses, margin, profit, stock value) need
  cost access; otherwise they are empty. Ask an admin to add you to
  `prod.governance.user_access` ([runbook](runbook.md#grant-or-revoke-data-access)).
* **History starts Aug 2025**, so last-year values exist from Aug 2026 on.
* **Data is synthetic:** a simulated shop database in Neon.

## Change a dashboard

1. Edit the `[dev]` dashboard in the Databricks UI.
2. Save it to the template:
   `bash scripts/bundle.sh <project> dev capture-dashboard <key>`
   (keys: `sales_overview`, `inventory_overview`, `finance_overview`).
3. A new field must exist in the metric view first (`src/metric_views/*.yaml`).
4. Check and push:

   ```bash
   .venv/Scripts/python -m pytest projects/<project>   # fields exist, same design as Sales
   bash scripts/bundle.sh <project> dev deploy
   bash scripts/bundle.sh <project> dev verify          # runs every widget query
   ```

The tests keep the three dashboards alike: same theme, page types, six KPI cards with a
comparison, and an About page.
