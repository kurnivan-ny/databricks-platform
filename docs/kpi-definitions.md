# KPI definitions

For: anyone who needs the exact formula of a KPI. The [KPI catalog](kpi-catalog.md) lists every KPI with
its owner, direction and target; this page explains the formulas and rules behind them. Every KPI is
implemented **once**, in a Unity Catalog metric view (`projects/<project>/src/metric_views/`), so dashboards,
SQL and Genie return the same numbers. Sales KPIs are also restated in Python
(`projects/sales/src/sales/kpis.py`); unit tests pin them and the job's quality checks compare them with the
metric views on every run. All data is synthetic.

| Section | Project |
|---|---|
| [Sales](#base-measures-gold-tables-additive) (base measures, comparable-store rule, prior year) | sales |
| [Merchandising](#merchandising-kpis-metric-views-merchandising_) | merchandising |
| [CRM](#crm-and-customer-service) | crm |
| [Supply chain](#supply-chain-kpis-scm-project) | scm |
| [Online and omnichannel](#online--omnichannel-kpis-sales-project-phase-8), [hours, baskets, payments, calendar](#hours-baskets-payments-voids-omnichannel-and-calendar-kpis-sales-project-phase-132) | sales |
| [Loss prevention](#loss-prevention-and-availability-kpis-inventory-project-phase-8), [stock health](#stock-health-and-near-expiry-kpis-inventory-project-phase-133) | inventory |
| [Store operations and HR](#store-operations-and-hr-kpis-store_ops-project) | store_ops |
| [Finance](#finance-kpis-finance-project-phase-138) | finance |
| [Forecast](#forecast-kpis-forecasting-project) | forecasting |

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

## Merchandising KPIs (metric views `merchandising_*`)

Built by the `merchandising` project; same rules as above (`*_py` = same store, product and
calendar day one year earlier). Net sales, COGS and gross margin are the sales project's
definitions (STORE channel of `gold.fct_sales_product_day`, after returns). Promo share uses
*sales before returns* (gross sales − discounts) because promotion sales carry no returns.

| KPI | Measure | Formula |
|---|---|---|
| Promo net sales | `promo_net_sales` | gross − discount of the sales that carried a promotion id (`fct_sales_product_day.promo_*`, before returns) |
| Promo share | `promo_share` | promo net sales ÷ sales before returns (`sales_before_returns` = gross sales − discounts) |
| Promo discount rate | `promo_discount_rate` | promo discounts ÷ promo gross sales |
| Supplier funding | `promo_funding` | promo discounts × the funding % of the calendar promotion covering the store, product and day (**confidential**) |
| Promo uplift | `promo_uplift_pct` | units sold on promo days ÷ baseline units − 1 (no last year) |
| Markdowns | `markdown_amount` | (list price − average price charged) × units sold, list price from the price history (approximation, day grain; **confidential**) |
| Markdown % | `markdown_pct` | markdowns ÷ gross sales at list price (**confidential**) |
| Price changes | `price_change_count` | list-price changes (markdown starts and ends are separate) |
| Listed SKUs | `assortment_breadth` | listed store-product pairs at month end ÷ store-months |
| Active SKU rate | `active_sku_rate` | listed SKU-months that sold ÷ listed SKU-months |
| Range depth | `assortment_depth` | average stock units of listed SKUs ÷ listed SKU-months |
| GMROI | `gmroi` | gross margin (net sales − COGS, after returns, as in sales) ÷ average stock value at cost, for the selected months (**confidential**) |

**Baseline.** For each store, product and promotion, the average units per day over the 28
days before the promotion started, leaving out days under any promotion; empty when fewer
than 14 days exist. It ignores season, weekday and stockouts. The weekly forecast of phase 9
fills `forecast_baseline_units` and the metric view uses it first.

### Phase 13.4: assortment, price, promo ROI, vendors and open-to-buy

Metric views `merchandising_product_metrics` (fact `fct_merchandising_product_month`: product and month, chain-wide, STORE channel), `merchandising_competitor_metrics` (`fct_merchandising_competitor_week`: Monday, product, competitor), `merchandising_vendor_metrics` (`fct_merchandising_vendor_month`: supplier and month) and `merchandising_category_metrics` (`fct_merchandising_category_month`: category and month); promo ROI extends `merchandising_promo_metrics`, elasticity and markdown effectiveness extend `merchandising_price_metrics`. These facts are chain-level (no store, so no region filter). Cogs, margins, stock value, budgets and supplier income are **confidential**. Thresholds marked *placeholder* are not agreed targets.

| KPI | Measure | Formula |
|---|---|---|
| Sell-through | `sell_through_pct` | units sold ÷ (opening stock + units received), stock ledger of `fct_inventory_stock_day` (SALE movements; OPENING and RECEIPT as received; opening = closing stock of the previous month). Over several months the ratio of the sums |
| ABC class | dimension `abc_class` | products ranked by net sales of the month and the two before; A = the products making the first 80 % of net sales (the product crossing 80 % included), B = to 95 %, C = the rest and products without sales (80 / 15 / 5, the usual Pareto cut-offs; a product can change class) |
| Class A share | `class_a_sales_share`, `class_a_skus` | net sales of class A ÷ net sales; products in class A |
| New-product index | `new_product_index` | (net sales ÷ products selling, products first sold in the last 90 days) ÷ (the same for established products), in the same selection. The original range (first sale on the first sales day) is not new |
| Own brand | `own_brand_share`, `own_brand_margin_pct`, `own_brand_margin_share` | own-brand net sales ÷ net sales; own-brand (net sales − cogs) ÷ own-brand net sales; own-brand ÷ total gross margin. Own brand = current brand flag of core |
| Consignment vs outright | `consignment_share`, `consignment_margin_share`, `consignment_gmroi`, `outright_gmroi`, dimension `purchase_model` | purchase type from the product terms in force at month end; GMROI = gross margin ÷ average stock value at cost (consignment stock belongs to the supplier, so its GMROI is indicative) |
| Price index | `price_index`, `weighted_price_index`, `kvi_price_index`, `dearer_share` | our list price in force on the check Monday ÷ competitor price (100 % = same price); weighted by the product's net sales that week; KVI = ABC class A of the month; dearer share = checks with ratio above 1 ÷ checks |
| Price elasticity | `price_elasticity` | median over price changes of at least 2 % of ((units per day in the 28 days after ÷ units per day in the 28 days before) − 1) ÷ price change %, chain-wide, at least 14 days on each side; empty for products without such a change. Indicative: seasonality, promotions and range changes are not removed |
| Markdown effectiveness | `markdown_sell_through`, `markdown_margin_pct` | for markdown starts: units sold from the start to the day before the next price change ÷ chain closing stock the day before the start; (net sales − cogs) ÷ net sales of the same window |
| Promo ROI | `promo_roi`, `promo_inc_margin`, `promo_cost`, `promo_roi_before_funding` | incremental margin = (units − baseline) × the day's margin per unit ((net sales − cogs) ÷ units), on promotion days with a baseline and sales; promo cost = promo discounts − supplier funding; ROI = incremental margin ÷ promo cost (above 1 = earned back). The baseline is the 28-day average before the promotion; `forecast_baseline_units` stays reserved: the forecast is per store, channel, category and week, too coarse for a product baseline |
| Halo / cannibalisation | `promo_halo_index`, `halo_units` | units of non-promoted products on days when the category has a promoted product in the store ÷ the same number of days at the store's usual units of non-promoted products on plain days (month and its neighbours) − 1; below 0 = cannibalisation |
| Open-to-buy | `otb_budget`, `otb_committed`, `otb_remaining`, `otb_used_pct`, `otb_received`, `otb_received_pct` | budget = `merch.otb_plan` at cost; committed = PO lines placed in the month (po_qty × current unit cost, `fct_scm_inbound_day`), consignment excluded; remaining = budget − committed; received = quantity received on those lines × unit cost |
| Vendor delivery | `vendor_fill_rate`, `vendor_on_time_pct`, `vendor_otif_pct` | goods-received PO lines of `fct_scm_inbound_day` by PO month and supplier: received ÷ ordered quantity; lines on time ÷ lines; lines on time and in full ÷ lines |
| Back margin | `vendor_income`, `vendor_back_margin`, `vendor_back_margin_pct`, `vendor_total_margin_pct` | supplier income = listing fee + display fee + volume rebate invoices (`merch.supplier_income`, by the month the period ends; never rafaksi) ; back margin = supplier income + settled rafaksi (`fct_merchandising_rafaksi_month`, read once, so nothing is counted twice); % = ÷ net sales; total margin % = (gross margin + back margin) ÷ net sales |

## CRM and customer service

Metric views `crm_member_metrics`, `crm_store_metrics`, `crm_campaign_metrics`,
`crm_service_metrics`, `crm_nps_metrics`, `crm_rfm_metrics`, `crm_voucher_metrics` (project `crm`). Customers appear only as pseudonymous IDs. Money is USD.

| KPI | Definition |
|---|---|
| Members | members at month end (joined, not erased); averaged over the months you filter to |
| New members | members whose join month is in the period |
| Active members | members who bought in the last 12 months (month end, averaged); empty for the first 11 months of history |
| Repeat rate | active members with 2 or more receipts in those 12 months ÷ active members |
| Churn rate | **monthly**: last month's active members who are not active this month (no purchase for 12 months, or erased) ÷ last month's active members. The yearly rate in the KPI catalog needs 24 months of history |
| Member net sales / share | net sales of receipts with a member (same definition as net sales); share = ÷ net sales of all receipts |
| Member ATV, non-member ATV | net sales ÷ transactions, for member and for other receipts (returns lower net sales, only sales count as transactions) |
| Points earned, redeemed, expired | ledger points by entry type (`EARN`, `REDEEM`, `EXPIRE`); returns book a `REVERSAL` |
| Outstanding points, points liability | month-end balance (sum of the ledger), averaged over the period; liability = points × 0.01 (assumed value of a point) |
| Response rate | members who bought within 7 days of a campaign ÷ members contacted; counted when the window closes |
| Return on spend | net sales of those first purchases ÷ campaign cost (closed campaigns). Attributed, **not incremental**: there is no holdout group |
| Tickets, resolution time | tickets opened in the month; hours from opening to resolution, resolved tickets only |
| Resolved within SLA | resolved tickets closed in 48 hours or less (placeholder SLA) ÷ resolved tickets |
| CSAT | rated tickets scored 4 or 5 ÷ rated tickets (target 90 %) |
| Vouchers (O2O) | issued = vouchers given to members online or in store, counted in the month issued; redemption rate = redeemed ÷ issued (vouchers still active count as not redeemed; the ended-voucher rate uses redeemed ÷ (redeemed + expired)); cross-channel share = redeemed in the other channel than issued (online to store, store to online) ÷ redeemed; discount cost = voucher discount, already inside the receipt's line discounts so net sales are after it (confidential); basket uplift = voucher receipt vs the member's average basket of the 90 days before, a before/after comparison with no holdout group. Forward-only: no data before the source began |
| NPS | 100 × (promoters − detractors) ÷ answers; promoters score 9-10, detractors 0-6. Per selling store and channel; online orders without a fulfilling store book to S900 |
| Points breakage | points expired ÷ points earned in the same period (an approximation: expired points were earned earlier) |
| Member penetration | member net sales ÷ net sales (`member_sales_share`) and member receipts ÷ receipts (`member_transaction_share`), per selling store |
| CAC | cost of campaigns with a closed response window ÷ members whose first-ever purchase is the purchase that answered the campaign. Attributed, not incremental |
| RFM score, segment | per month, among members who have bought: recency (days since last purchase), frequency (receipts in 12 months) and monetary value (net sales in 12 months), each 1-5 by position (equal values share a score). **New** = first purchase in the last 3 months, **Champions** R, F, M all 4-5, **Loyal** R and F 3-5, **At risk** R 1-2 and F 3-5, **Hibernating** R and F 1-2, **Potential** R 3-5 and F 1-2 |
| Cohort retention | cohort = month of the first purchase; share of the cohort that bought in month 0, 1, 2 ... after it |
| Re-activated members, rate | members who bought after 3 or more full months without a purchase; rate = ÷ members whose previous purchase was 4 or more months back |
| Days between purchases | days between two consecutive purchase days of a member, booked to the later month; sum of days ÷ number of intervals |
| Omnichannel buyers | members with a store and an online receipt in the same month ÷ members who bought |
| CLV | (net sales of the last 12 months × the region's gross margin % of those months ÷ months in the window, max 12) per active member × expected lifetime in months = 1 ÷ monthly churn rate, at most 36. Gross margin from the sales fact (cogs), so it is confidential |

* **Tier in month** is rebuilt from the net points earned in the 12 months before the month
  (SILVER from 1,250, GOLD from 2,900), because the source keeps only today's tier.
  `current_tier` is today's source tier.
* `*_py` is last year: flows (sales, visits, points, tickets, campaigns) cover the same
  calendar days one year earlier; counts and balances are the value 12 months earlier.
  No `*_py` before 12 months of history exist.

## Changing a definition

Steps: [runbook](runbook.md#change-tables-kpis-or-the-dashboard). For sales, also update `src/sales/kpis.py` and
its unit test; the quality checks fail the job if the metric view and the Python reference disagree.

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
| Cycle time (phase 13.6, `scm_cycle_time_metrics`) | Inbound / outbound / end-to-end cycle (`inbound_cycle_days`, `outbound_cycle_days`, `end_to_end_days`) and P90 (`p90_*`) | average (P90 = `PERCENTILE_APPROX` 0.9) of last minus first step time of completed orders: PO created to goods receipt at the DC; store order to store goods receipt. Purchase and delivery orders are not linked order by order, so end to end = inbound average + outbound average, and its P90 = the sum of the two P90 (upper bound). Stages: supplier (PO to arrival), DC receiving (arrival to receipt), DC processing (store order to goods issue), transit (issue to store arrival), store receiving |
| Capacity (`scm_dc_capacity_metrics`) | DC capacity use (`capacity_utilisation_pct`), days over 90 / 100 % | Σ units handled ÷ Σ daily capacity, where units handled = DC labour units received + shipped (online orders from the DC included) and capacity = `scm.dc_capacity.capacity_units_day` of the month; working day = a day with labour rows. Days over 90 % / 100 % count working days above that share |
| Trucks (`scm_truck_metrics`) | Fill rate (`fill_rate_units_pct`, `fill_rate_m3_pct`), average trip fill, trips under 60 %, stops, km, units per km | Σ loaded ÷ Σ capacity (units or m3); trips with fill < 60 % ÷ trips; Σ stops ÷ trips; Σ distance ÷ trips; Σ loaded units ÷ Σ km |
| Online cost (`scm_online_cost_metrics`, confidential) | Online cost per order (`online_cost_per_order`) | estimate: DC-fulfilled online orders × units per online order (units ÷ receipts of the virtual online store S900) × the DC's outbound labour cost per unit of the month, ÷ orders. Picking and packing labour only: no courier, packaging or last-mile cost in the data |
| Replenishment (`scm_replenishment_metrics`) | Units shipped and fill | goods-issue units of `REPLENISH` store orders per store, category and week; the forecast comparison is in the forecasting views (`replenishment_accuracy`, `replenishment_bias`) |

## Online / omnichannel KPIs (sales project, phase 8)

Implemented once in the metric view `sales_channel_metrics`
(`projects/sales/src/metric_views/`), on the month fact `fct_sales_channel_month` (store, month,
channel). The store KPIs above stay in `sales_store_metrics` and read the `STORE` channel of
physical stores only; online never enters sales per m2, conversion, ATV, UPT, ASP or
same-store sales growth. Online orders book to the fulfilling store, or to the virtual store
`S900 Online` (no region: a region-restricted user does not see those rows). Last year is the
same store, channel and calendar days one year earlier.

| KPI (measure) | Formula |
|---|---|
| Online net sales (`online_net_sales`) | net sales of the `ONLINE` channel (gross − discounts − returns, excl. VAT) |
| Online share (`online_share`) | online net sales ÷ net sales of all channels |
| Online orders (`online_sales_orders`) | online sales receipts with lines (returns excluded) |
| Online AOV (`online_aov`) | online net sales ÷ online orders |
| Click & collect share (`click_collect_share`) | online orders with `fulfillment_type = CLICK_COLLECT` ÷ online orders |
| Online return rate (`online_return_rate`) | online returns ÷ online gross sales |

Web sessions, online conversion and online cancel rate arrive in phase 13.2 (below).

## Hours, baskets, payments, voids, omnichannel and calendar KPIs (sales project, phase 13.2)

One metric view per fact (`sales_hourly_metrics`, `sales_basket_*`, `sales_payment_metrics`,
`sales_void_*`, `sales_web_metrics`, `sales_online_order_metrics`, `sales_o2o_metrics`,
`sales_giftcard_metrics`, `sales_calendar_metrics`). Hours, voids and the calendar read physical
stores; baskets and payments include online. Last year is the same store and calendar day one year
earlier (same weekday for hours). A gift card sold is a liability, never net sales.

| KPI (measure) | Formula |
|---|---|
| Sales per hour (`sales_per_hour`) | net sales ÷ store-hours with a sale receipt |
| Peak-hour share (`peak_hour_share`) | net sales in each store-day's busiest hour ÷ net sales |
| Items per basket / basket value | units ÷ receipts; (gross − discounts) ÷ receipts |
| Categories per basket, multi-category share | distinct categories per receipt; receipts with 2+ categories ÷ receipts |
| Category penetration (`category_penetration`) | receipts with the category ÷ receipts |
| Attach rate (`attach_rate`), pair lift | receipts with A and B ÷ receipts with A; lift = both × all ÷ (A × B) |
| Payment share (`cash_share`, `card_share`, `qris_share`, `ewallet_share`, `gift_card_share`) | sale value paid by the method ÷ sale value; sales − refunds = net sales |
| Void rate (`void_rate`), void value rate | voids ÷ sale receipts; void value ÷ gross sales |
| Web conversion (`online_conversion_rate`) | completed web/app orders ÷ web sessions |
| Online cancel rate (`online_cancel_rate`) | cancelled ÷ (completed + cancelled) orders; reasons customer, out of stock, payment failed |
| BORIS share (`boris_share`) | online returns made in store ÷ (store + courier returns) |
| Uncollected rate (`uncollected_rate`) | click & collect orders never picked up ÷ click & collect orders |
| Endless-aisle sales (`endless_aisle_sales`) | sales of online orders placed by store staff, booked to the ordering store |
| Store-fulfilled share (`store_fulfilled_share`) | online orders fulfilled by a store ÷ online orders |
| Gift card sales / redemptions / breakage / outstanding | ledger ISSUE of cards / −REDEEM / −EXPIRE / issued − redeemed − expired (latest day; month-end by month) |
| Aligned net sales (`aligned_net_sales`) | net sales vs the day with the same Idul Fitri offset last year inside the Ramadan and Lebaran window, else the same weekday; only days with a last-year value count |
| Same-weekday net sales, comparable (aligned), new-store share | same against `comparable_date_ly`; comparable stores only; net sales of stores not yet comparable ÷ net sales |

Existing `_py` and YoY measures stay unchanged; the aligned ones are extra. Void rate per employee
is not a KPI: receipts are not attributed to cashiers, so employees are ranked by their voids
against the store average (dashboard scorecard).

## Loss prevention and availability KPIs (inventory project, phase 8)

Implemented once in the metric view `inventory_loss_metrics` on `fct_inventory_loss_day` (store,
product, day; stores only). Every ratio is a ratio of sums. Cost values are confidential
(ABAC mask); retail values use the current list price. **Last year** here is the same store,
product and **weekday** one year earlier (364 days), so a weekly count day lines up with last
year's count day.

| KPI (measure) | Formula |
|---|---|
| Shrink / damage units (`shrink_units`, `damaged_units`) | units of `SHRINK` / `DAMAGE` stock movements |
| Shrinkage (`shrinkage`, confidential) | (shrink + damage units) × current unit cost |
| Shrinkage % of sales (`shrinkage_pct`) | (shrink + damage units) × list price ÷ net sales of the store channel; **target 1.5 % (placeholder)**. Count adjustments are shown separately (`count_adj_units`, `count_adj_value`) |
| Count accuracy (`count_accuracy`) | cycle-count lines with counted = system quantity ÷ lines counted; **target 97 % (placeholder)** |
| Lost sales (`lost_sales`) | lost units × shelf price of the day (list price when nothing sold that day) |
| Lost sales % of demand (`lost_sales_pct`) | lost units ÷ (units sold + lost units), demand per selling store in all channels |
| On-shelf availability (`availability_rate`) | store-product-days with closing stock > 0 ÷ store-product-days (1 − stockout rate) |

Lost units of online orders shipped from a DC are booked to `S900` and are not store stockouts,
so they are not in this view.

## Stock health and near-expiry KPIs (inventory project, phase 13.3)

Implemented once in the metric views `inventory_health_metrics` (fact `fct_inventory_health_day`, store, product, day: the stock-day calendar), `inventory_expiry_metrics` and `inventory_dc_expiry_metrics` (facts `fct_inventory_expiry_week`, `fct_inventory_dc_expiry_week`: one row per location, perishable product and weekly Monday check) and `inventory_dc_scrap_metrics` (DC scrap from `fct_inventory_dc_stock_day`). Stock is a level: `*_now` measures read the latest day or latest check; shares over a period are ratios of sums over the days or checks. Values at cost are confidential. All thresholds are **placeholders**. Last year = same calendar day (health) or same Monday, 364 days earlier (expiry).

| KPI (measure) | Formula |
|---|---|
| Days since last sale | days from the last day with units sold (SALE movements) to the day; a pair that never sold counts from its first movement |
| Aged stock (`aged_units_90_now`, `aged_value_90_now`, `aged_unit_share_90_now`, `aged_share_90_now`; also 60 and 180 days) | closing stock > 0 with days since last sale over 90 (60, 180); value at current unit cost; share = aged ÷ stock on hand (units or value), latest day. Over a period (`aged_unit_share_90`, `aged_share_90`) = Σ aged ÷ Σ stock over the days |
| Overstock (`overstock_units_now`, `overstock_value_now`, `overstock_unit_share_now`) | closing stock of store-products whose days of cover exceed 60: closing stock ÷ (units sold in the last 28 days ÷ 28). Needs 28 days of history and sales in them (a pair with no sale in 28 days is aged stock, not overstock). The units are the whole closing stock of such a store-product, not only the part above 60 days |
| Core SKU (`core_sku`) | per store and category the best sellers (units sold, last 90 days up to the latest day) that together make 80 % of the category's units, the product crossing 80 % included; one flag per store and product, applied to every day |
| Core-SKU availability (`core_availability`) | core store-product-days with closing stock > 0 ÷ core store-product-days |
| Negative stock days (`negative_stock_days`) | store-product-days with closing stock < 0 (more sold than the ledger holds). A warn rule on the stock facts and a data quality signal for loss prevention; normally 0 |
| Stock-to-sales ratio (`stock_to_sales`) | Σ stock value ÷ (Σ sales at cost × 30) over the days = average stock value ÷ monthly sales at cost; sales at cost = units sold × current unit cost. 1.0 = one month of sales in stock |
| Near expiry (`expiring_7d_units_now`, `expiring_30d_units_now`, `expiring_30d_value_now`, shares) | units expiring within 7 / 30 days (30 includes 7) at the latest weekly check, at current unit cost, ÷ the stock of the checked products on the check day. Per week, `expiring_*_units` sums the checks of the period |
| Scrapped vs at risk (`scrap_vs_at_risk`) | scrap units from the check day to six days after ÷ units expiring within 7 days at the check, for checks with 7 complete days. Indicative: the ledger has no batches, so the units are not the same ones |
| DC near expiry and scrap (`dc_expiring_30d_units_now`, `dc_scrapped_units`) | the same for distribution centres; `dc_scrapped_units` equals `dc_scrap_units` of the SCM view |
| Purchase type (`purchase_type`) | OUTRIGHT or CONSIGNMENT of the product's current terms (`merch.product_terms`); a dimension of the stock health, near-expiry and loss measures, so stock value, shrink and scrap can be split. Unknown = OUTRIGHT |

## Store operations and HR KPIs (store_ops project)

Implemented once in the metric views `store_ops_shift_metrics`, `store_ops_staffing_metrics`,
`store_ops_headcount_metrics` and (phase 13.7) `store_ops_staffing_hour_metrics`,
`store_ops_audit_metrics`, `store_ops_safety_metrics`, `store_ops_safety_mix_metrics` and
`store_ops_cash_metrics` (`projects/store_ops/src/metric_views/`). Every ratio is a ratio of
sums, and every KPI with `compare` has a last-year (`*_py`) and a change (`*_yoy` or `*_yoy_pts`)
measure for the same store, role and calendar day (headcount: the same month). Stores only; DC
labour is in the supply chain KPIs. Labour cost is confidential.

| Group | KPI (measure) | Formula |
|---|---|---|
| Labour | Labour hours (`labour_hours`) | hours worked: actual end - actual start of WORKED shifts (overtime included) |
| | Labour cost (`labour_cost`, confidential) | (hours worked + 0.5 x overtime hours) x hourly rate; the staff cost line of the finance P&L |
| | Sales per labour hour (`sales_per_labour_hour`) | net sales (STORE channel) ÷ labour hours |
| | Labour cost % of sales (`labour_cost_pct`, confidential) | labour cost ÷ net sales |
| | Visitors per labour hour (`traffic_per_labour_hour`) | door-counter traffic ÷ labour hours |
| | Conversion rate (`conversion_rate`) | transactions ÷ traffic (the sales definition, over the staffed store-days) |
| Attendance | Schedule adherence (`schedule_adherence_pct`) | hours worked inside the planned window ÷ scheduled hours; absent and sick shifts count 0, a late start lowers it, overtime does not raise it (target 95 %) |
| | Absenteeism (`absenteeism_pct`) | (ABSENT + SICK shifts) ÷ scheduled shifts (target 3 %) |
| | Overtime (`overtime_pct`) | overtime hours ÷ hours worked |
| | Late arrivals (`late_shift_rate`, `avg_late_minutes`) | WORKED shifts that started after the planned start ÷ worked shifts; minutes late ÷ late shifts |
| People | Headcount (`headcount`) | employees on the payroll, averaged over the days of each month, then over the months selected |
| | Joiners / leavers (`joiners`, `leavers`) | employees whose `hired_at` / `left_at` falls in the month |
| | Staff turnover (`staff_turnover_pct`) | leavers x 12 ÷ the sum of the monthly average headcounts (annualised) |
| | Trainings per employee (`trainings_per_employee`) | completed training courses ÷ headcount (the source has no training hours) |
| Productivity (13.7) | Sales per FTE (`sales_per_fte`) | net sales ÷ (labour hours ÷ 173.33); 173.33 = 40 hours a week × 52 ÷ 12 (placeholder), so the result is the sales of one full-time month and a part month compares with a full one |
| Staffing by hour (13.7, `store_ops_staffing_hour_metrics`) | Required staff hours | per store, day and trading hour: GREATEST(1, receipts ÷ 1.2). 1.2 receipts per staff hour is a **data-derived proposal** (median of the two best stores) and the minimum of one person a **placeholder standard**. Receipts come from the sales hour fact (STORE channel); trading hours are the hours that fact has |
| | Scheduled / present staff hours | the part of each planned shift (every status) / of each worked shift (actual times) that falls inside the clock hour; staff time outside the trading hours is not counted |
| | Staffing gap (`gap_staff_hours`, `staffing_gap_pct`) | scheduled − required staff hours; ÷ required |
| | Understaffed / overstaffed hours (`understaffed_pct`, `overstaffed_pct`) | store-hours with scheduled < required / scheduled > 1.5 × required, over all store-hours (placeholder targets 10 % and 20 %) |
| | Staffing coverage, receipts per staff hour | scheduled ÷ required; receipts ÷ scheduled staff hours |
| Audits (13.7) | Average audit score (`avg_audit_score`) | Σ scores ÷ audits (every audit counts once; target 80 is a placeholder), by store, audit type (`STORE_STANDARDS`, `SAFETY_COMPLIANCE`, `CLEANLINESS`) and month |
| | Failed item rate, audits below 80 | Σ failed ÷ Σ checklist items; audits with score < 80 ÷ audits |
| Safety (13.7) | Incident rate (`incident_rate`) | store incidents × 200,000 ÷ hours worked by store staff (the OSHA basis). DC incidents are counted but have no hours in this project, so the rate covers stores only |
| | Lost-time hours / cases, near-miss share | Σ lost-time hours; incidents with lost time × 200,000 ÷ hours; near misses ÷ incidents. Severity mix and type mix in `store_ops_safety_mix_metrics` |
| Cash control (13.7, confidential amounts) | Counts that balance, short counts | count with \|difference\| < 1 ÷ counts; difference ≤ −1 ÷ counts. difference = counted − expected; expected = opening float + cash sales − cash refunds |
| | Cash over/short, absolute difference | Σ difference (negative = short); Σ \|difference\|, also as a share of expected cash |
| | Repeated shorts (`repeat_short_cashiers`) | cashiers with 3 or more short counts in a month (placeholder rule), counted once per month |
| | Voids per cashier day, shorts-voids correlation | till voids (sales `fct_sales_void_cashier_day`) ÷ cash counts; `CORR(short counts, voids)` over cashier-months |

## Finance KPIs (finance project, phase 13.8)

Metric views `finance_metrics` (extended), `finance_company_metrics` (extended), `finance_budget_metrics`,
`finance_capex_metrics`, `finance_forecast_metrics` and `finance_working_capital_metrics`
(`projects/finance/src/metric_views/`). New Neon sources: `finance.opex_budget`, `finance.store_capex`,
`finance.depreciation` (insert-only).

| Group | KPI | Definition |
|---|---|---|
| Four-wall and EBITDA | Four-wall profit = EBITDA (`four_wall_profit`, `ebitda`) | `operating_profit_after_losses`: net sales − COGS − inventory losses − rent, staff, utilities, marketing. No head-office cost is allocated to stores and the P&L carries **no depreciation**, so this is the profit before depreciation. Margins ÷ net sales |
| | Depreciation, EBIT | straight-line charge from the capex items (starts the month after the spend); EBIT = EBITDA − depreciation, so EBITDA = EBIT + depreciation |
| | Occupancy cost % (`occupancy_cost_pct`) | (rent + utilities) ÷ net sales |
| | Breakeven sales (`breakeven_sales`), sales above breakeven | operating expenses ÷ gross margin after losses % (all four expense lines are treated as fixed, an approximation: marketing is 2 % of sales); cushion = 1 − breakeven ÷ net sales |
| | Store ranking | dashboard scorecard: `RANK()` of the four-wall profit of the filtered months |
| Payback (`fct_finance_store_payback`) | Payback period (`payback_years`) | capex to date ÷ EBITDA of the last 12 closed months. Only with 12 months of history and positive EBITDA: otherwise **placeholder** status (no number) |
| Budget (`fct_finance_opex_budget_month`) | Expense variance, variance % | actual − budget per store, month and category over rows that have a budget; positive = overspend |
| Forecast (`fct_finance_forecast_month`) | Forecast net sales | **placeholder method**: 3-month run rate (average net sales of the 3 closed months before the month; the running month and the next two reuse the last 3 closed months). The forecasting project is not used: its forecast is weekly units per category, not a store money total |
| | Forecast accuracy | 1 − Σ\|actual − forecast\| ÷ Σ actual over closed months with a forecast; forecast vs budget over months with a budget |
| Working capital (`fct_finance_working_capital_month`) | DIO (`dio_days`) | average month-end stock value at current unit cost (stores + DCs) ÷ (COGS ÷ days in the period); month-end snapshots are averaged, never summed |
| | DIO of owned stock | outright store stock ÷ outright cost of sales per day; consignment stock is the supplier's until sold. The split by purchase type is available for stock and cost of sales only: the sales and merchandising gold carry no purchase type, so a **margin split by purchase type could not be built** |
| | Cash conversion cycle (placeholder) | DIO − DPO; DPO is a **placeholder of 30 days** (no supplier invoice or payment-term data in any gold table); sales are paid at the till, so receivable days are 0 |
| | Gift card liability | outstanding gift card and store credit balance at month end (sales `fct_sales_giftcard_day`), averaged over the period |
| Supply chain (company P&L) | DC labour cost, profit after supply chain | scm `fct_scm_productivity_day` manpower cost; profit after supply chain = company operating profit − DC labour cost. Transport has no cost source and DC rent (`finance.dc_expenses`) is not ingested, so those are not included |


## Forecast KPIs (forecasting project)

The forecast is a weekly store-category forecast: store × channel × product category × week, and the
target is demand = units sold + lost units (stockouts, stores only); actuals use the same definition.
Implemented once in the metric views `forecast_accuracy_metrics` and `forecast_outlook_metrics`
(`projects/forecasting/src/metric_views/`). Every ratio is a ratio of sums. A target week is compared
with the forecast made before it (as-of), once per horizon, so pick one horizon when adding up units.

| KPI (measure) | Formula |
|---|---|
| Forecast error / MAPE (`forecast_mape`) | Σ\|actual units − forecast units\| ÷ Σ actual units (weighted MAPE) |
| Forecast accuracy (`forecast_accuracy`) | 1 − `forecast_mape` |
| Forecast bias (`forecast_bias`) | (Σ forecast − Σ actual) ÷ Σ actual; positive = too high |
| Benchmark error (`benchmark_mape`) | the same error for the seasonal-naive forecast (units of the same week last year; the recent 4-week average for series younger than a year) |
| Improvement vs benchmark (`forecast_improvement_pct`) | 1 − `forecast_mape` ÷ `benchmark_mape` |
| Forecast value added (`forecast_value_added`, `fva_pct`) | `benchmark_mape` − `forecast_mape` in WAPE points; FVA % = that ÷ `benchmark_mape` (the same number as the improvement vs benchmark). Negative = the model is worse than last year's number |
| Tracking signal (`tracking_signal`) | per series (store, channel, category) and horizon: cumulative (forecast − actual) ÷ MAD, over the weeks seen so far, from week 4. \|TS\| > 4 = biased. In the metric view it is Σ error ÷ mean \|error\| of the selected rows, exact for one series over all weeks |
| Biased series (`biased_series`, `biased_share`) | series flagged in at least one selected week; share = biased series-weeks ÷ series-weeks with a signal |
| Service level (`service_level`, `benchmark_service_level`) | share of series-weeks where actual units ≤ forecast units. A forecast-based proxy: stock on hand is not compared, so a forecast that is always too high scores 100 % (read it with the bias) |
| Demand covered (`covered_demand_pct`) | Σ min(actual, forecast) ÷ Σ actual |
| Forecast units, net sales (`forecast_units`, `forecast_net_sales`) | Σ forecast units; forecast units × the series' average net price per unit over its last 13 weeks |
| Replenishment accuracy / bias (`replenishment_accuracy`, `replenishment_bias`) | units the DC shipped to a store for a category in the week (`fct_scm_replenishment_week`) against the store forecast of the same category and week (STORE + ONLINE channels, one stock); 1 − Σ\|shipped − forecast\| ÷ Σ forecast; (Σ shipped − Σ forecast) ÷ Σ forecast. Product grain is not available (the forecast is per category); weeks outside the scm history stay empty |
| Mean APE (`mean_ape`) | plain average of \|error\| ÷ actual per store, channel and week (weeks with no sales skipped) |

## Proposed business numbers

These numbers were placeholders. On 2026-12-22 they were replaced by values derived from the data (DEV
copy of PROD: 6 stores in 2025, 8 in 2026). They are **proposals and wait for business sign-off**; nobody
has agreed them. When an owner agrees one, set `status: agreed` (targets file) or `target_source: agreed`
(catalog). Rule for targets: the 2025 actual (last full year) improved a little. Floors: worst decile of
store-months. Alert thresholds: 5th/95th percentile (warning) and 1st/99th (critical) of daily values over
the last 365 days.

Store health targets, floors and alerts (`projects/retail_overview/src/targets/kpi_targets.yml`):

| Number | Was | Now | Basis |
|---|---|---|---|
| Sales growth vs LY target / floor | 5 % / -20 % | 10 % / -5 % | comparable-store growth 2026 is +12.9 % (2025 has no last year); floor = 7-day p10 |
| Margin after losses target / floor | 25 % / 10 % | 47 % / 45 % | 2025 actual 46.6 % (+0.4 pt); p10 of store-months 45.1 % |
| Availability target / floor | 97 % / 85 % | 99.2 % / 97.5 % | 2025 actual 99.07 %; p10 97.6 % |
| Shrink + scrap target / floor | 1 % / 4 % | 1.95 % / 2.8 % | 2025 actual 2.05 % (-5 %); p90 2.77 % |
| NPS target / floor | 40 / -20 | 27 / -4 | 2025 actual 23.5 (+3.5); p10 -3.6 |
| Audit score target / floor | 90 / 60 | 91 / 83 | 2025 actual 88.6 (+2.4); p10 83.3 |
| Understaffing gap target / floor | 5 % / 30 % | 21 % / 35 % | 2025 gap at the new 1.2 standard 22.6 % (-5 %); p90 35 % |
| Cash counts short target / floor | 2 % / 20 % | 3.2 % / 6 % | 2025 actual 3.3 % (-5 %); p90 6.2 % |
| Voids per receipt target | 1 % | 2.4 % | 2025 actual 2.5 % (-5 %) |
| Store DIO target | 45 days | 11.4 days | 2025 actual 11.95 days (-5 %) |
| Forecast accuracy target | 75 % | 85 % | 2026 actual 83.1 % (no 2025 forecast) |
| Store health score target | 75 | 70 | 25th percentile of 2026 scores re-computed with these numbers |
| Health weights | 15/20/15/15/10/10/10/5 % | unchanged | judgement: sales and margin 35 %, supply 30 %, customer 10 %, store operations 25 %; the data cannot rank importance |

Alert thresholds (warning / critical): sales drop vs LY -10 % / -20 % became -11 % / -23 %; availability
93 % / 90 % became 95.7 % / 92.9 %; voids per receipt 3 % / 5 % became 7.3 % / 10 % (the old 3 % was above the
median day, so the rule fired constantly); audit 80 / 70 became 82 / 80; cash short 10 % / 20 % became 6 % / 8 %.

Other standards:

| Number | Was | Now | Basis |
|---|---|---|---|
| Staffing standard (receipts per staff hour) | 1.5 | 1.2 | median of the two best stores by receipts per scheduled staff hour (S004 1.21, S002 1.13); no store reaches 1.5. This raises the required hours, so the understaffing gap rises from 16.6 % to 22.6 % (2025) |
| Minimum cover (1 person per trading hour) and overstaffed headroom (1.5 x) | placeholder | unchanged | no data to derive them from |
| CRM service SLA | 48 h | 48 h | kept: 99.1 % of 4,949 resolved tickets met it (median 12.8 h, p95 33.5 h); a 24 h standard would be met by 82 % |
| DC capacity, truck capacity | from source | unchanged | already source columns (`dc_capacity.capacity_units_day`, `truck_trips.capacity_units`), not constants |
| Days payable outstanding (finance) | 30 days | 30 days, still a placeholder | the sources hold no supplier payment terms (`merch.supplier_terms` is back margin only), so a purchase-weighted DPO cannot be computed |
