# Sales KPI definitions

Business definitions agreed for the `sales` project. They are implemented **once**, in the
Unity Catalog metric views under `projects/sales/src/metric_views/`. The dashboard and any
SQL or Genie user get the same numbers from there. `projects/sales/src/sales/kpis.py`
restates the formulas in Python. Unit tests pin them, and the job's quality checks compare
the metric views against them on every run.

> All data is synthetic: the OLTP simulator writes it into Neon and the job ingests it. No
> real or production data is used.

## Base measures (gold tables, additive)

| Measure | Definition |
|---|---|
| Gross sales | Σ quantity × unit price of **sales** lines |
| Discounts | Σ discount amount of sales lines |
| Returns | Σ refunded net amount of **return** lines |
| **Net sales** | gross sales − discounts − returns (excluding VAT) |
| COGS | Σ quantity × unit cost of sold units − cost of returned units |
| Transactions | number of **sales** receipts (returns excluded) |
| Units sold | Σ quantity on sales receipts |
| Traffic | visitors counted by the store door counter |
| Selling area | store selling area in m², counted once per store-month |

## KPIs (metric view `sales_store_metrics`)

| KPI | Measure | Formula |
|---|---|---|
| Net sales | `net_sales` | gross − discounts − returns |
| Same-store sales growth | `same_store_sales_growth` | Σ net sales of comparable stores ÷ Σ their net sales same days last year − 1 |
| Gross margin | `gross_margin` | net sales − COGS |
| Gross margin % | `gross_margin_pct` | gross margin ÷ net sales |
| Sales per m² | `sales_per_m2` | monthly net sales ÷ selling area (with several store-months selected, the average per store-month) |
| Traffic | `traffic` | Σ visitors |
| Conversion rate | `conversion_rate` | transactions ÷ traffic |
| ATV (average transaction value) | `atv` | net sales ÷ transactions |
| UPT (units per transaction) | `upt` | units sold ÷ transactions |
| ASP (average selling price) | `asp` | net sales ÷ units sold, so **ATV = UPT × ASP** |
| Return rate | `return_rate` | returns ÷ gross sales |
| Discount rate | `discount_rate` | discounts ÷ gross sales |

Gross margin and gross margin % are also available **by product category** in the
`sales_category_metrics` metric view.

Every ratio is a ratio of sums, computed at whatever level you query (store, region, month,
total). Ratios are never averages of per-store ratios.

## Comparable (same-store) rule

A store is **comparable** in a month once it has traded **12 full calendar months** before
that month.

| Store | Opened | First full month | Comparable from |
|---|---|---|---|
| S005 Lakeside Mall | 2025-09-15 | 2025-10 | 2026-10 |
| S006 Airport Outlet | 2026-03-01 | 2026-03 | 2027-03 |

SSSG includes only comparable stores that have prior-year data, on both sides of the ratio.
Only physical stores count: the virtual online store `S900` (`dim_store.is_virtual`) and online
sales (`channel = 'ONLINE'`) are never part of the store KPIs.

## Prior year and year-on-year

* `*_py` measures cover the **same store and the same calendar days one year earlier**
  (like-for-like). For the current, incomplete month, the comparison therefore uses the
  same days of last year's month.
* `*_yoy` is the relative change (`0.05` = +5 %). Used for amounts and counts: net sales,
  gross margin, sales per m², traffic, transactions, ATV, UPT, ASP.
* `*_yoy_pts` is the change in percentage points (`0.012` = +1.2 pts). Used for rates:
  gross margin %, conversion rate, return rate, discount rate.

## Changing a definition

1. Change the measure in the metric view YAML.
2. Change the matching function in `src/sales/kpis.py` and its unit test.
3. Update this page.

The quality checks fail the job if the metric view and the Python reference disagree.

## Supply chain KPIs (scm project)

Implemented once in the metric views `scm_inbound_metrics`, `scm_outbound_metrics`,
`scm_fulfillment_metrics`, `scm_productivity_metrics`, `scm_journey_metrics` and
`scm_dc_stock_metrics` (`projects/scm/src/metric_views/`). The same rules apply: every ratio is
a ratio of sums, and every KPI with `compare` has a last-year (`*_py`) and a change
(`*_yoy` or `*_yoy_pts`) measure for the same DC, store and calendar days. Orders count on the
day they were created. Region applies to store-level data only; a DC serves several regions, so
purchase orders, DC stock and DC labour are network-level.

| Group | KPI (measure) | Formula |
|---|---|---|
| Inbound | Inbound lead time (`inbound_lead_time_days`) | hours from PO release to goods receipt ÷ received lines ÷ 24 |
| | Inbound on time (`inbound_on_time_pct`) | received lines with goods receipt ≤ the supplier's promised date ÷ received lines |
| | Supplier OTIF (`supplier_otif_pct`) | received lines on time **and** received ≥ ordered ÷ received lines |
| | Shortage rate / qty (`shortage_rate`, `shortage_qty`) | ordered units not received ÷ ordered units (received lines) |
| | Quantity accuracy (`qty_accuracy_pct`) | 1 − Σ\|received − ordered\| ÷ Σ ordered (received lines) |
| | Dock-to-stock (`dock_to_stock_hours`) | hours from arrival at the DC (step 5) to goods receipt (step 8) |
| | PO aging (`po_aging_days`) | days since release of open lines (to the latest inbound event) ÷ open lines |
| Outbound | Fill rate (`fill_rate_pct`) | shipped ÷ ordered units on issued delivery orders |
| | Outbound lead time / on time (`outbound_lead_time_days`, `outbound_on_time_pct`) | days from store order to goods issue; issued within the outbound SLA hours (steps 1-8 of `scm.sla`) |
| | Delivery on time (`delivery_on_time_pct`) | arrived by the ETA ÷ arrived deliveries |
| | Store OTIF (`store_otif_pct`) | arrived on time **and** store received ≥ shipped ÷ deliveries received by the store |
| | Perfect order (`perfect_order_pct`) | OTIF with no store feedback ÷ deliveries received by the store |
| | GR + POD complete (`pod_completeness_pct`) | deliveries issued 5+ days ago with store receipt and proof of delivery ÷ those deliveries |
| | Transit lead time (`transit_lead_time_days`) | days from goods issue to store receipt |
| | Transport cost per unit (`transport_cost_per_unit`, confidential) | transport cost ÷ shipped units |
| Online | Online fulfilment time (`ecom_fulfillment_hours`) | hours from order (promise − 24 h) to dispatch (delivery) or ready for pickup (click and collect) |
| | Online promise kept (`online_promise_met_pct`) | delivered or collected by the promise ÷ delivered or collected orders |
| DC | Output per hour (`output_per_hour`) | units processed ÷ manpower hours |
| | Productivity vs target (`productivity_achievement_pct`) | units processed ÷ (hours × the month's target output per hour) |
| | Order achievement (`order_achievement_pct`) | units shipped (DC labour log, OUTBOUND) ÷ the monthly plan spread over its days |
| | DC stock, days of cover, stockout rate (`dc_stock`, `dc_days_of_cover`, `dc_stockout_rate`) | latest-day stock; average stock ÷ average units out per day; DC-product-days with no stock ÷ all |
