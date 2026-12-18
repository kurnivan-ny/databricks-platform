# Dashboard guide

How to read the business dashboards, and how to change them. Five minutes.

![Business projects](diagrams/business-projects.svg)

| Dashboard | Answers | Pages |
|---|---|---|
| **Sales & Store Performance** (`sales`) | How much do we sell, and which stores convert visitors? | Sales · Store performance · About |
| **Inventory** (`inventory`) | Do we have the right stock, or too much or too little? | Stock · Products & replenishment · Loss prevention & availability · Scrap · Stock health · Near expiry · About |
| **Finance** (`finance`) | Do stores make money, and are we on budget? | Profit & loss · Costs · Company P&L · Four-wall & EBITDA · Budget variance · Working capital · About |
| **Supply Chain** (`scm`) | Do suppliers deliver, and do stores and online customers get goods on time? | Overview · Inbound · Outbound & transport · DC stock & productivity · About |
| **Merchandising & Pricing** (`merchandising`) | Do promotions, prices and range earn their keep? | Promotions · Pricing & range · Rafaksi · Assortment & ABC · Price & competition · Promo ROI · Vendors & back margin · Open-to-buy · About |
| **Store Operations** (`store_ops`) | Are stores staffed right, and do people show up? | Labour & staffing · Attendance & schedule · People · About |
| **Customer & Loyalty** (`crm`) | Who are our members, what share of sales do they make, how do campaigns and customer service perform? | Overview · Members & loyalty · Campaigns · Customer service · About |
| **Retail Overview** (`retail_overview`) | How is the whole business doing against target, which stores need attention, what should we order or mark down? | Overview · Store health · Alerts · Recommendations · P&L · About |
| **Demand Forecast** (`forecasting`) | How many units will stores sell in the next weeks, and how good was the forecast? | Overview · Next weeks · About |

In DEV the names start with `[dev] `. Two admin dashboards are for the platform team only (the
`ops` schema is not granted to viewers); see [Platform Ops](../projects/platform_ops/README.md):

| Dashboard | Question | Pages |
|---|---|---|
| **Platform Ops** | Did last night's jobs run, are the loads on time and the data rules passing? | Overview · Ingestion · Jobs & runs · Data quality · About |
| **Platform Usage & Governance** | What would the platform cost, who may see what, who uses what? | Usage & cost · Access & usage · SQL performance · Lineage & impact · Storage & optimization · Security & audit · About |

## Read a page

![Dashboard anatomy](diagrams/dashboard-anatomy.svg)

1. **Set the filters first.** They sit on the *Filters* page and apply to every page.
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
| Category | all | Inventory and Merchandising (Sales has *Store type*) |
| DC | all | Supply Chain only; Region applies to store-level data (deliveries, store-fulfilled online orders) |
| Month status | *Closed month* | Inventory, Finance, Supply Chain, Merchandising and Customer & Loyalty; add *Month to date* to see the running month |
| Tier | all | Customer & Loyalty, member pages only (the tier the member held in the month) |

**Why "Closed month"?** The running month is not finished: sales, costs and deliveries are
still coming in, so trend lines would drop at the end. *Stock on hand* and *Stock value*
always show the latest day and ignore the month filters.

## Good to know

* **Numbers agree everywhere.** Every KPI comes from a metric view (`sales_store_metrics`, `sales_category_metrics`,
  `inventory_metrics`, `finance_metrics`, `finance_company_metrics`, `scm_*_metrics`, `merchandising_*_metrics`, `crm_*_metrics`), the same formula for dashboards, SQL and Genie.
  Formulas: [KPI definitions](kpi-definitions.md) and each project README.
* **Finance revenue = Sales revenue.** Finance reads net sales and COGS from the sales project,
  and a check fails the job if they differ.
* **Hidden values in PROD.** Cost columns (COGS, expenses, margin, profit, stock value, markdowns, supplier funding) need
  cost access; otherwise they are empty. Ask an admin to add you to
  `prod.governance.user_access` ([runbook](runbook.md#grant-or-revoke-data-access)).
* **History starts Jan 2025**, so last-year values exist from Jan 2026 on.
* **Data is synthetic:** a simulated shop database in Neon.

## Change a dashboard

Each business dashboard is **generated** from a spec,
`projects/<project>/dashboards/<name>.spec.yml`. The design (theme, cards, charts, filters)
lives once in `shared/python/platform_common/dashboards`, so never edit the `.lvdash.json`
by hand.

1. A new field must exist in the metric view first (`src/metric_views/*.yaml`).
2. Edit the spec: add or change a widget, a dataset or a filter.
3. Generate, test, deploy and verify:

   ```bash
   .venv/Scripts/python scripts/build_dashboards.py generate   # spec -> .lvdash.json
   .venv/Scripts/python -m pytest                              # design rules, fields exist
   bash scripts/bundle.sh <project> dev deploy
   bash scripts/bundle.sh <project> dev verify                 # runs every widget query
   ```
4. Commit the spec **and** the generated JSON. CI fails if they disagree.

A widget in the spec, for example a KPI card:

```yaml
- type: kpi                    # kpi · trend · month_bars · stacked_month_bars · area · heatmap
  name: kpi_net_sales          # movers · bars · bars_cy_ly · scatter · scorecard · text · owner
  at: [0, 2, 2, 4]             # x, y, width, height on the 12-column grid
  dataset: fin_metrics
  measure: net_sales
  target: net_sales_py         # last year by default; target_label: Budget for a budget
  title: Net sales
  description: Excl. VAT
  format: usd                  # usd · pct · num · num2 · one · int
  better: up                   # up · down (costs) · neutral: colour of the change %
```

Scorecard SQL can format text with macros: `@yoy(x)`, `@yoy_pts(x)`, `@money(x)`, `@pct(x)`.

**Trying a layout in the UI?** Edit the `[dev]` dashboard, then
`bash scripts/bundle.sh <project> dev capture-dashboard <key>` writes it back to the JSON.
Copy what you like into the spec and run `generate`: the spec wins.

The tests keep every business dashboard alike: same theme, page types, six KPI cards with a
comparison, and an About page.
