# KPI catalog

One list of every business KPI, for all divisions: [`catalog/kpis.yml`](../catalog/kpis.yml).
Each KPI is listed **once** there, with its owner, direction and target. The formula itself
lives in the metric views.

![KPI tree](diagrams/kpi-tree.svg)

## What it is used for

| Consumer | Today |
|---|---|
| Metric views | each measure is written once with `compare:`; `_py` and `_yoy` (or `_yoy_pts` for rates) are generated. A test checks the catalog against the views. |
| Dashboard specs, About pages, Genie | written by hand from the same wording; generating them from the catalog is a later step |
| ABAC | `confidential` marks the measures that need the cost mask (set on columns through `tables.yml`) |

The formula itself (`expr`) lives in the metric view; `shared/tests/test_kpi_catalog.py`
checks that every `existing` KPI is in the views it lists and that its `_py` / `_yoy` /
`_yoy_pts` measures match `compare`.

## Fields in one minute

| Field | Meaning |
|---|---|
| `better` | `up` = higher is good (green ▲), `down` = lower is good (opex, stockouts), `neutral` = grey |
| `compare` | `yoy` = relative change vs last year, `yoy_pts` = change in points (for rates), empty = no comparison |
| `target` | a fixed number, or a table with a target per month (budget, SCM plan) |
| `confidential` 🔒 | cost or profit: hidden in PROD without cost access |
| `status` | `existing` = in a metric view today, `planned` = comes with its division |

## Rules

* **Ratios are ratios of sums**, computed at the level you query; never averages of ratios.
* **Closed items only** for on-time and lead-time rates; open items show up in *aging*.
* **Shortage and over-delivery are separate**, so they cannot cancel out.
* **One name, one meaning.** A KPI used by several divisions (`net_sales`, `cogs`) has one
  entry and lists every metric view that exposes it.
* Changing a definition: edit the catalog and the measure (once, with `compare:`) in the
  same pull request; steps in the [runbook](runbook.md#change-tables-kpis-or-the-dashboard).
  Details per KPI for sales: [KPI definitions](kpi-definitions.md).

## KPIs by division

🔒 = confidential (cost access needed) · *(planned)* = arrives with its division.

### Sales (incl. online channel)

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Gross sales** `gross_sales` | Sales value at list price before discounts and returns | ↑ higher |  |
| **Discounts** `discounts` | Price reductions given on sale lines | – neutral |  |
| **Returns** `returns` | Net value refunded on return receipts | ↓ lower |  |
| **Net sales** `net_sales` | Revenue excluding VAT after discounts and returns | ↑ higher | per month (`finance.sales_budget`) |
| **Same-store sales growth** `same_store_sales_growth` | Net sales growth of stores open 12+ full months, same days last year | ↑ higher |  |
| **COGS** `cogs` 🔒 | Cost of the units sold minus cost of units returned | – neutral |  |
| **Gross margin** `gross_margin` 🔒 | Net sales left after the cost of goods | ↑ higher |  |
| **Gross margin %** `gross_margin_pct` 🔒 | Share of net sales kept as gross margin | ↑ higher |  |
| **Sales per m²** `sales_per_m2` | Monthly net sales per m² of selling area | ↑ higher |  |
| **Traffic** `traffic` | Visitors counted by the door counters | ↑ higher |  |
| **Transactions** `transactions` | Sale receipts (returns excluded) | ↑ higher |  |
| **Units sold** `units_sold` | Units on sale receipts | ↑ higher |  |
| **Conversion rate** `conversion_rate` | Share of visitors who buy | ↑ higher |  |
| **ATV** `atv` | Average transaction value | ↑ higher |  |
| **UPT** `upt` | Units per transaction | ↑ higher |  |
| **ASP** `asp` | Average selling price per unit (ATV = UPT × ASP) | ↑ higher |  |
| **Return rate** `return_rate` | Share of gross sales refunded | ↓ lower |  |
| **Discount rate** `discount_rate` | Share of gross sales given as discount | ↓ lower |  |
| **Online net sales** `online_net_sales` | Net sales of the online channel, excl. VAT | ↑ higher |  |
| **Online share** `online_share` | Share of net sales sold online | ↑ higher |  |
| **Online orders** `online_sales_orders` | Online sales receipts with lines (returns excluded) | ↑ higher |  |
| **Click & collect share** `click_collect_share` | Share of online orders collected in store | – neutral |  |
| **Online return rate** `online_return_rate` | Share of online gross sales refunded | ↓ lower |  |
| **Web sessions** `web_sessions` | Visits to the web shop | ↑ higher |  |
| **Online conversion** `online_conversion_rate` | Share of web sessions that order | ↑ higher |  |
| **Online cancel rate** `online_cancel_rate` | Cancelled share of online orders placed | ↓ lower |  |
| **Sales per hour** `sales_per_hour` | Net sales per trading hour | ↑ higher |  |
| **Peak-hour share** `peak_hour_share` | Share of the day's sales in its busiest hour | – neutral |  |
| **Items per basket** `items_per_basket` | Units per sale receipt | ↑ higher |  |
| **Basket value** `basket_value` | Sale value per receipt before returns | ↑ higher |  |
| **Categories per basket** `categories_per_basket` | Distinct categories per receipt | ↑ higher |  |
| **Multi-category baskets** `multi_category_share` | Receipts with 2+ categories | ↑ higher |  |
| **Category penetration** `category_penetration` | Receipts containing the category | – neutral |  |
| **Attach rate** `attach_rate` | Receipts with A that also have B | ↑ higher |  |
| **QRIS / cash / card / e-wallet / gift card share** `qris_share` ... | Share of sale value by payment method | – neutral |  |
| **Void rate** `void_rate` | Voids per sale receipt | ↓ lower |  |
| **BORIS share** `boris_share` | Online returns made in a store | – neutral |  |
| **Uncollected rate** `uncollected_rate` | Click & collect never picked up | ↓ lower |  |
| **Endless-aisle sales** `endless_aisle_sales` | Online orders placed by store staff | ↑ higher |  |
| **Store-fulfilled share** `store_fulfilled_share` | Online orders served by a store | – neutral |  |
| **Gift card sales / redemptions / breakage / outstanding** `gift_card_sales` ... | Gift card ledger (a liability, not net sales) | – |  |
| **Net sales vs aligned LY** `aligned_net_sales` | Lebaran-aligned year-on-year net sales | ↑ higher |  |
| **Comparable-store net sales (aligned)** `comp_store_net_sales` | Aligned same-store growth | ↑ higher |  |
| **New-store share** `new_store_share` | Net sales of stores not yet comparable | – neutral |  |
| **Online AOV** `online_aov` | Average online order value | ↑ higher |  |
| **Online cancel rate** `online_cancel_rate` *(planned)* | Share of online orders cancelled | ↓ lower |  |

### Merchandising & pricing

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Sell-through %** `sell_through_pct` | Units sold ÷ (opening stock + units received), from the stock ledger | ↑ higher |  |
| **Promo net sales** `promo_net_sales` | Net sales of lines sold on promotion | – neutral |  |
| **Promo share** `promo_share` | Share of net sales sold on promotion | – neutral |  |
| **Promo uplift** `promo_uplift_pct` | Extra units sold during a promotion versus the baseline (28-day average before it; the weekly forecast replaces it in phase 9) | ↑ higher |  |
| **Promo ROI** `promo_roi` 🔒 | Incremental margin ÷ promo cost (discount net of supplier funding) | ↑ higher | 1.0 = break-even (placeholder) |
| **Markdowns** `markdown_amount` 🔒 | Value of seasonal price reductions (list price − shelf price) × units | ↓ lower |  |
| **Markdown %** `markdown_pct` 🔒 | Markdowns as a share of gross sales at list price | ↓ lower |  |
| **Price changes** `price_change_count` | Number of list-price changes | – neutral |  |
| **Listed SKUs** `assortment_breadth` | Products listed per store (average) | – neutral |  |
| **GMROI** `gmroi` 🔒 | Gross margin earned per dollar of average stock at cost | ↑ higher |  |
| **Promo discount rate** `promo_discount_rate` | Discount given on promotion lines as a share of their gross sales | – neutral |  |
| **Rafaksi entitlement** `rafaksi_entitlement` 🔒 | What suppliers owe for promotions and markdowns (promo funding; markdown price drop × units × support share, not consignment) | – neutral |  |
| **Rafaksi claimed** `rafaksi_claimed` 🔒 | Value of the claims submitted to suppliers | ↑ higher |  |
| **Rafaksi approved** `rafaksi_approved` 🔒 | Value of the claims approved | ↑ higher |  |
| **Rafaksi settled** `rafaksi_settled` 🔒 | Rafaksi paid (invoice deduction or credit note); feeds the finance P&L line *Rafaksi received* | ↑ higher |  |
| **Rafaksi unclaimed** `rafaksi_unclaimed` 🔒 | Entitlement never claimed (leakage), months whose claims are due | ↓ lower |  |
| **Leakage %** `rafaksi_leakage_pct` 🔒 | Unclaimed ÷ entitlement | ↓ lower |  |
| **Recovery rate** `rafaksi_recovery_rate` 🔒 | Settled ÷ entitlement | ↑ higher |  |
| **Approval rate** `rafaksi_approval_rate` | Decided claims that were not rejected | ↑ higher |  |
| **Days to settle** `rafaksi_avg_days_to_settle` | Average days from submission to settlement | ↓ lower |  |
| **Promo and markdown cost net of rafaksi** `rafaksi_net_cost` 🔒 | Promo discounts + markdown price drop − rafaksi settled | ↓ lower |  |
| **Rafaksi outstanding** `claim_outstanding` 🔒 | What suppliers still owe on open claims | ↓ lower |  |
| **Supplier funding** `promo_funding` 🔒 | Supplier share of the promotion discount | – neutral |  |
| **Active SKU rate** `active_sku_rate` | Listed SKUs that sold in the month | ↑ higher |  |
| **Range depth** `assortment_depth` | Average stock units per listed SKU | – neutral |  |
| **Class A share of sales** `class_a_sales_share` | Net sales share of class A products (ABC: first 80 % of net sales) | – neutral |  |
| **Class A products** `class_a_skus` | Products in ABC class A | – neutral |  |
| **Own-brand share of sales** `own_brand_share` | Own-brand net sales ÷ net sales | – neutral |  |
| **Own-brand gross margin %** `own_brand_margin_pct` 🔒 | Gross margin of own brands ÷ their net sales | – neutral |  |
| **Own-brand share of margin** `own_brand_margin_share` 🔒 | Own-brand gross margin ÷ gross margin | – neutral |  |
| **Consignment share of sales** `consignment_share` | Consignment net sales ÷ net sales | – neutral |  |
| **Consignment share of margin** `consignment_margin_share` 🔒 | Consignment gross margin ÷ gross margin | – neutral |  |
| **GMROI consignment / outright** `consignment_gmroi`, `outright_gmroi` 🔒 | Gross margin per dollar of average stock at cost, by purchase type (consignment is indicative) | ↑ higher |  |
| **New-product success index** `new_product_index` | Net sales per product first sold in the last 90 days ÷ per established product | ↑ higher | 1.0 = on par (placeholder) |
| **Price index** `price_index` | Our list price ÷ competitor price, average of weekly checks (100 % = same) | – neutral |  |
| **Price index (sales-weighted)** `weighted_price_index` | The same weighted by the product's net sales that week | – neutral |  |
| **KVI price index** `kvi_price_index` | Sales-weighted index of key-value items (ABC class A) | – neutral | 100 % (placeholder) |
| **Checks where we are dearer** `dearer_share` | Share of competitor checks with our price above theirs | ↓ lower |  |
| **Price elasticity (median)** `price_elasticity` | Change in units per day ÷ price change, 28 days after vs before, changes of 2 % or more (indicative) | – neutral |  |
| **Markdown sell-through** `markdown_sell_through` | Units sold during a markdown ÷ chain stock at its start | ↑ higher |  |
| **Margin after markdown** `markdown_margin_pct` 🔒 | Gross margin % of sales made during markdowns | ↑ higher |  |
| **Promo incremental margin** `promo_inc_margin` 🔒 | Margin on units above the baseline on promotion days | ↑ higher |  |
| **Promo cost** `promo_cost` 🔒 | Promo discounts − supplier funding | ↓ lower |  |
| **Halo / cannibalisation** `promo_halo_index` | Non-promoted units in the category on promotion days vs usual − 1 (below 0 = cannibalisation) | – neutral |  |
| **OTB budget** `otb_budget` 🔒 | Open-to-buy budget at cost per category and month | – neutral |  |
| **Purchases committed** `otb_committed` 🔒 | Purchase orders placed at cost (consignment excluded) | – neutral |  |
| **OTB remaining** `otb_remaining` 🔒 | Budget − committed | ↑ higher |  |
| **Budget used** `otb_used_pct` 🔒 | Committed ÷ budget | – neutral | 100 % (placeholder) |
| **Committed purchases received** `otb_received_pct` 🔒 | Received ÷ committed, at cost | ↑ higher |  |
| **Vendor fill rate** `vendor_fill_rate` | Quantity received ÷ ordered on goods-received PO lines | ↑ higher |  |
| **Vendor on-time delivery** `vendor_on_time_pct` | PO lines received by the promised date | ↑ higher |  |
| **Vendor on time and in full** `vendor_otif_pct` | Lines on time and in full | ↑ higher |  |
| **Supplier income** `vendor_income` 🔒 | Listing fees, display fees and volume rebates invoiced (never rafaksi) | ↑ higher |  |
| **Back margin** `vendor_back_margin` 🔒 | Supplier income + settled rafaksi | ↑ higher |  |
| **Back margin %** `vendor_back_margin_pct` 🔒 | Back margin ÷ net sales | ↑ higher |  |
| **Margin % incl. back margin** `vendor_total_margin_pct` 🔒 | (Gross margin + back margin) ÷ net sales | ↑ higher |  |
| **Vendor rafaksi recovery** `vendor_rafaksi_recovery` 🔒 | Rafaksi settled ÷ entitlement due, per supplier | ↑ higher |  |

### CRM & customer service

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Active members** `active_members` | Members who bought in the last 12 months | ↑ higher |  |
| **New members** `new_members` | Members who signed up in the period | ↑ higher |  |
| **Member sales share** `member_sales_share` | Share of net sales made by members | ↑ higher |  |
| **Repeat rate** `repeat_rate` | Share of buying members who bought more than once | ↑ higher |  |
| **Churn rate** `churn_rate` | Share of last year's active members who did not return | ↓ lower |  |
| **Customer lifetime value** `clv` 🔒 | Monthly gross margin of an active member × expected lifetime (1 ÷ monthly churn, max 36 months) | ↑ higher |  |
| **Points liability** `points_liability` 🔒 | Value of loyalty points not yet redeemed | – neutral |  |
| **Campaign response** `campaign_response_rate` | Share of contacted members who bought | ↑ higher |  |
| **Campaign ROI** `campaign_roi` 🔒 *(planned)* | Incremental gross margin per dollar of campaign cost | ↑ higher |  |
| **Service tickets** `tickets` | Complaints and questions opened | ↓ lower |  |
| **Resolution time** `avg_resolution_hours` | Average hours to close a ticket | ↓ lower |  |
| **CSAT** `csat` | Share of satisfied ticket ratings (4–5 of 5) | ↑ higher | 90 % |
| **Member transaction share** `member_transaction_share` | Share of receipts that carry a loyalty member | ↑ higher |  |
| **NPS** `nps` | Share of promoters (9–10) minus share of detractors (0–6), in points | ↑ higher |  |
| **NPS survey answers** `nps_responses` | Survey answers on sales receipts (about 1.5 % of receipts) | – neutral |  |
| **Promoter share** `promoter_share` | Share of answers scored 9 or 10 | ↑ higher |  |
| **Detractor share** `detractor_share` | Share of answers scored 0 to 6 | ↓ lower |  |
| **Points breakage** `points_breakage_rate` | Points that expired unused ÷ points earned | – neutral |  |
| **Cost per new buyer (CAC)** `cac` 🔒 | Closed campaign cost ÷ members whose first purchase was a campaign response | ↓ lower |  |
| **Scored members** `scored_members` | Members who have bought, with an RFM score (month-end average) | ↑ higher |  |
| **Champions share** `champion_share` | Scored members with recency, frequency and monetary score all 4–5 | ↑ higher |  |
| **Members who bought** `active_buyers` | Members with a sale receipt in the month | ↑ higher |  |
| **Cohort retention** `retention_rate` | Share of a first-purchase cohort that bought in a given month of age | ↑ higher |  |
| **Re-activated members** `reactivated_members` | Members who bought after 3 or more months without a purchase | ↑ higher |  |
| **Re-activation rate** `reactivation_rate` | Re-activated members ÷ members idle for 3 or more months | ↑ higher |  |
| **Days between purchases** `avg_purchase_interval_days` | Average days between two consecutive purchase days of a member | ↓ lower |  |
| **Omnichannel buyers** `omnichannel_share` | Buying members who bought both in store and online in the month | ↑ higher |  |

### Inventory (incl. loss prevention)

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Units received** `units_received` | Units added by opening stock and deliveries | – neutral |  |
| **Stock on hand** `current_stock` | Closing stock on the latest day | – neutral |  |
| **Stock value** `current_stock_value` 🔒 | Stock on hand at current unit cost | – neutral |  |
| **Average stock** `avg_stock` | Daily closing stock averaged over the days | – neutral |  |
| **Units sold per day** `avg_daily_units_sold` | Units sold per day on average | ↑ higher |  |
| **Days of cover** `days_of_cover` | Days the average stock lasts at current sales | – neutral |  |
| **Stockout rate** `stockout_rate` | Share of store-product-days with no stock | ↓ lower |  |
| **Inventory turnover** `inventory_turnover` | How often the average stock sells | ↑ higher |  |
| **Units on order** `units_on_order` *(planned)* | Units ordered from the DC, not yet received | – neutral |  |
| **On-shelf availability** `availability_rate` | Share of store-product-days with stock on hand | ↑ higher |  |
| **Lost sales** `lost_sales` | Retail value of demand lost because the shelf was empty | ↓ lower |  |
| **Shrinkage** `shrinkage` 🔒 | Stock value lost to theft, loss and damage, at cost | ↓ lower |  |
| **Shrinkage % of sales** `shrinkage_pct` | Shrink and damage at retail as a share of net sales (store channel) | ↓ lower | 1.5 % (placeholder) |
| **Scrap units** `scrap_units` | Units of expired goods thrown away at stores | ↓ lower |  |
| **Scrap (cost)** `scrap_cost` 🔒 | Expired goods thrown away at stores, at current unit cost | ↓ lower |  |
| **Scrap (retail)** `scrap_retail` | Expired goods thrown away at stores, at current list price | ↓ lower |  |
| **Scrap % of sales** `scrap_pct` | Scrap at retail as a share of net sales (store channel) | ↓ lower |  |
| **Scrap rate** `scrap_rate` | Scrap units as a share of units received of perishable products | ↓ lower |  |
| **Total loss (cost)** `total_loss_cost` 🔒 | Shrink, damage and scrap at current unit cost | ↓ lower |  |
| **Total loss (retail)** `total_loss_retail` | Shrink, damage and scrap at current list price | ↓ lower |  |
| **Count accuracy** `count_accuracy` | Share of counted store-products where system stock matched the count | ↑ higher | 97 % (placeholder) |
| **Damaged units** `damaged_units` | Units written off as damaged | ↓ lower |  |
| **Aged stock (units)** `aged_unit_share_90_now` | Share of units on hand with no sale for over 90 days, latest day | ↓ lower |  |
| **Aged stock value** `aged_value_90_now` 🔒 | Stock at cost with no sale for over 90 days | ↓ lower |  |
| **Aged stock share (value)** `aged_share_90_now` 🔒 | Share of the stock value with no sale for over 90 days | ↓ lower |  |
| **Overstock (units)** `overstock_unit_share_now` | Share of units in store-products with more than 60 days of cover | ↓ lower | 60 days of cover (placeholder) |
| **Overstock value** `overstock_value_now` 🔒 | Overstock at current unit cost | ↓ lower |  |
| **Core-SKU availability** `core_availability` | Share of store-product-days with stock for core SKUs (best sellers making 80 % of a category's units) | ↑ higher |  |
| **Stock-to-sales ratio** `stock_to_sales` 🔒 | Average stock value ÷ monthly sales at cost; 1.0 = one month of sales in stock | – neutral |  |
| **Negative stock days** `negative_stock_days` | Store-product-days with closing stock below zero (data quality signal) | ↓ lower | 0 |
| **Units expiring in 7 days** `expiring_7d_units_now` | Units at stores expiring within 7 days at the latest weekly check | ↓ lower |  |
| **Units expiring in 30 days** `expiring_30d_units_now` | Units at stores expiring within 30 days at the latest weekly check (includes the 7-day units) | ↓ lower |  |
| **Value expiring in 30 days** `expiring_30d_value_now` 🔒 | The same units at current unit cost | ↓ lower |  |
| **Share expiring in 30 days** `expiring_30d_share_now` | Units expiring within 30 days ÷ perishable stock on the check day | ↓ lower |  |
| **Scrapped vs at risk** `scrap_vs_at_risk` | Scrap in the 7 days from a check ÷ units expiring within 7 days at it (indicative) | – neutral |  |
| **DC units expiring in 30 days** `dc_expiring_30d_units_now` | Units at distribution centres expiring within 30 days at the latest check | ↓ lower |  |
| **DC scrap units (inventory)** `dc_scrapped_units` | DC scrap from the DC stock fact, shown on the inventory dashboard (same numbers as `dc_scrap_units`, Supply chain) | ↓ lower |  |

### Supply chain (inbound, outbound, delivery & POD, online fulfillment)

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Inbound lead time** `inbound_lead_time_days` | Days from PO release to goods receipt, closed PO lines | ↓ lower | 3 days (placeholder; suppliers quote 7–14 days) |
| **Inbound on time** `inbound_on_time_pct` | Closed PO lines received by the date the supplier promised | ↑ higher |  |
| **Inbound over SLA** `inbound_over_sla_pct` | Closed PO lines received after the promised date | ↓ lower |  |
| **PO aging** `po_aging_days` | Average days since release of POs not yet received | ↓ lower |  |
| **Dock-to-stock** `dock_to_stock_hours` | Hours from arrival at the DC to goods receipt | ↓ lower |  |
| **Received qty** `received_qty` | Units received on closed PO lines | – neutral |  |
| **Quantity accuracy** `qty_accuracy_pct` | How closely received quantities match POs | ↑ higher | 99 % |
| **Shortage qty** `shortage_qty` | PO units not received at GR | ↓ lower |  |
| **Shortage rate** `shortage_rate` | Share of PO units not received | ↓ lower |  |
| **Over-received qty** `over_receipt_qty` | Units received above the PO | ↓ lower |  |
| **Supplier OTIF** `supplier_otif_pct` | PO lines delivered on time and in full | ↑ higher | 95 % |
| **Outbound lead time** `outbound_lead_time_days` | Days from STO created to goods issue | ↓ lower | 2 days |
| **Outbound on time** `outbound_on_time_pct` | Issued DOs within the outbound SLA (sum of the SLA hours of steps 1-8) | ↑ higher |  |
| **Outbound over SLA** `outbound_over_sla_pct` | Issued DOs over SLA | ↓ lower |  |
| **Aged open DOs** `do_aging_count` | Open DOs older than 3 days | ↓ lower | 0 |
| **Fill rate** `fill_rate_pct` | Share of ordered units shipped to stores | ↑ higher | 98 % |
| **Output per hour** `output_per_hour` | Units processed per manpower hour | ↑ higher | per month (`scm.targets`) |
| **Productivity vs target** `productivity_achievement_pct` | Output per hour against the target per brand | ↑ higher | 100 % |
| **Manpower cost per unit** `manpower_cost_per_unit` 🔒 | DC labour cost per unit processed | ↓ lower | $0.06 |
| **Delivery orders** `do_count` | Delivery orders created | – neutral |  |
| **Shipped qty** `gi_qty` | Units issued from the DC | ↑ higher |  |
| **Order achievement** `order_achievement_pct` | Units shipped (DC labour log) against the monthly plan | ↑ higher | 100 % |
| **Outstanding DO qty** `outstanding_do_qty` | Units on DOs not yet issued | ↓ lower | 0 |
| **Delivery on time** `delivery_on_time_pct` | DOs arriving at the store by the ETA | ↑ higher | 97 % |
| **Delivery late** `delivery_over_sla_pct` | DOs arriving after the ETA | ↓ lower |  |
| **Store OTIF** `store_otif_pct` | DOs received by the store on time (ATA ≤ ETA) and in full | ↑ higher | 95 % |
| **Perfect order** `perfect_order_pct` | OTIF DOs with no store feedback | ↑ higher |  |
| **GR + POD complete** `pod_completeness_pct` | DOs issued 5+ days ago with store GR and POD returned | ↑ higher | 100 % |
| **Store feedback** `store_feedback_count` | DOs with shortage, mismatch, over or damage | ↓ lower |  |
| **Transit lead time** `transit_lead_time_days` | Days from goods issue to store GR | ↓ lower |  |
| **Transport cost per unit** `transport_cost_per_unit` 🔒 | Transport cost per unit delivered | ↓ lower |  |
| **Online fulfillment time** `ecom_fulfillment_hours` | Hours from online order to dispatch or ready for pickup | ↓ lower | 24 hours |
| **Click & collect pickup** `click_collect_pickup_hours` | Hours from ready for pickup to collected | ↓ lower |  |
| **Online orders** `online_orders` | Online orders placed | – neutral |  |
| **Dispatched within 24 h** `online_dispatch_24h_pct` | Online orders dispatched or ready for pickup within 24 hours | ↑ higher |  |
| **Online promise kept** `online_promise_met_pct` | Delivered or collected online orders that met the 24-hour promise | ↑ higher |  |
| **DC stock on hand** `dc_stock` | Closing DC stock on the latest day | – neutral |  |
| **DC stock value** `dc_stock_value` 🔒 | DC stock at current unit cost | – neutral |  |
| **Units issued to stores** `dc_issued_units` | Units issued from the DCs to stores | – neutral |  |
| **DC days of cover** `dc_days_of_cover` | Average DC stock ÷ average units out per day | – neutral |  |
| **DC stockout rate** `dc_stockout_rate` | Share of DC-product-days with no stock | ↓ lower |  |
| **DC scrap units** `dc_scrap_units` | Units of expired goods thrown away at distribution centres | ↓ lower |  |
| **DC scrap (cost)** `dc_scrap_cost` 🔒 | DC scrap at current unit cost | ↓ lower |  |
| **End-to-end cycle time** `end_to_end_days` | Days from PO created to received at the DC, plus store order to received at the store (average of completed orders) | ↓ lower |  |
| **End-to-end cycle time P90** `p90_end_to_end_days` | Sum of the inbound and outbound P90 in days (an upper bound of the P90 of the whole chain) | ↓ lower |  |
| **Inbound cycle time** `inbound_cycle_days` | Days from PO created to goods receipt at the DC, completed purchase orders | ↓ lower |  |
| **Outbound cycle time** `outbound_cycle_days` | Days from store order created to store goods receipt, completed delivery orders | ↓ lower |  |
| **Order cycle time P90** `p90_cycle_days` | 9 in 10 completed orders are done within this many days | ↓ lower |  |
| **DC capacity use** `capacity_utilisation_pct` | Units handled (received plus shipped) against the daily capacity of the month, over working days | – neutral | 85 % (placeholder) |
| **Days over 90% of capacity** `days_over_90` | Working days with units handled above 90 percent of the DC capacity | ↓ lower |  |
| **Days over capacity** `days_over_100` | Working days with units handled above the DC capacity | ↓ lower | 0 |
| **Truck fill rate (units)** `fill_rate_units_pct` | Units loaded against the vehicle capacity in units, over the trips | ↑ higher | 80 % (placeholder) |
| **Truck fill rate (m3)** `fill_rate_m3_pct` | Volume loaded against the vehicle capacity in m3, over the trips | ↑ higher | 80 % (placeholder) |
| **Trips under 60% full** `under_60_trips_pct` | Share of truck trips with a fill rate below 60 percent | ↓ lower | 10 % (placeholder) |
| **Stops per trip** `stops_per_trip` | Delivery stops per truck trip | ↑ higher |  |
| **Km per trip** `km_per_trip` | Round-trip distance per truck trip | – neutral |  |
| **Units per km** `units_per_km` | Units delivered per km driven | ↑ higher |  |
| **Online cost per order (estimate)** `online_cost_per_order` 🔒 | Estimated pick and pack labour cost per online order shipped from a DC; no courier or packaging cost in the data | ↓ lower |  |

### Store operations & HR

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Labour hours** `labour_hours` | Hours worked in stores | – neutral |  |
| **Labour cost** `labour_cost` 🔒 | Store staff cost, the P&L staff cost line | ↓ lower |  |
| **Sales per labour hour** `sales_per_labour_hour` | Net sales per hour worked | ↑ higher |  |
| **Labour cost % of sales** `labour_cost_pct` 🔒 | Store staff cost as share of net sales | ↓ lower |  |
| **Visitors per labour hour** `traffic_per_labour_hour` | Door-counter visitors per hour worked | – neutral |  |
| **Schedule adherence** `schedule_adherence_pct` | Share of scheduled hours worked inside the planned window | ↑ higher | 95 % |
| **Absenteeism** `absenteeism_pct` | Share of scheduled shifts missed (absent or sick) | ↓ lower | 3 % |
| **Overtime** `overtime_pct` | Overtime hours as share of hours worked | ↓ lower |  |
| **Late arrivals** `late_shift_rate` | Worked shifts that started after the planned start | ↓ lower |  |
| **Headcount** `headcount` | Employees on the payroll, averaged over the days and months selected | – neutral |  |
| **Staff turnover** `staff_turnover_pct` | Annualised leavers ÷ average headcount | ↓ lower |  |
| **Trainings per employee** `trainings_per_employee` | Completed training courses per employee (the source has no training hours) | ↑ higher |  |
| **Sales per FTE** `sales_per_fte` | Net sales per full-time-equivalent month (173.33 worked hours) | ↑ higher |  |
| **Understaffed hours** `understaffed_pct` | Share of store-hours with fewer scheduled staff hours than the receipts need | ↓ lower | 10 % (placeholder) |
| **Overstaffed hours** `overstaffed_pct` | Share of store-hours with more than 1.5 times the staff hours the receipts need | ↓ lower | 20 % (placeholder) |
| **Staffing coverage** `staffing_coverage_pct` | Scheduled staff hours against required staff hours, trading hours only | – neutral | 100 % |
| **Receipts per staff hour** `receipts_per_staff_hour` | Sale receipts per scheduled staff hour | – neutral | 1.5 (placeholder standard) |
| **Staff present vs scheduled** `presence_pct` | Hours worked inside the trading hours over hours scheduled | ↑ higher |  |
| **Average audit score** `avg_audit_score` | Average score (0 to 100) of the store audits | ↑ higher | 80 (placeholder) |
| **Failed item rate** `failed_item_rate` | Failed checklist items over checked items | ↓ lower |  |
| **Audits below 80** `below_target_pct` | Share of audits with a score under 80 | ↓ lower |  |
| **Safety incidents** `incidents_total` | Incidents at stores and DCs, near misses included | ↓ lower |  |
| **Incident rate** `incident_rate` | Store incidents per 200,000 hours worked | ↓ lower |  |
| **Lost-time hours** `lost_time_hours_total` | Working hours lost to incidents | ↓ lower |  |
| **Lost-time case rate** `lost_time_rate` | Incidents with lost time per 200,000 hours worked | ↓ lower |  |
| **Near-miss share** `near_miss_share` | Near misses over incidents | – neutral |  |
| **Counts that balance** `balanced_count_pct` | Cash counts within $1 of expected | ↑ higher | 95 % (placeholder) |
| **Short counts** `short_count_pct` | Cash counts short by $1 or more | ↓ lower | 5 % (placeholder) |
| **Short count days** `short_count_days` | Cashier days with a short count | ↓ lower |  |
| **Cash over/short** `net_cash_difference` 🔒 | Counted minus expected cash | – neutral |  |
| **Cash difference (absolute)** `abs_cash_difference` 🔒 | Sum of the absolute count differences | ↓ lower |  |
| **Absolute difference share** `abs_difference_pct` 🔒 | Absolute difference over expected cash | ↓ lower | 0.5 % (placeholder) |
| **Cashiers with repeated shorts** `repeat_short_cashiers` | Cashier-months with 3 or more short counts | ↓ lower | 0 |
| **Voids per cashier day** `voids_per_count_day` | Till voids over the cashiers' counted days | ↓ lower |  |
| **Shorts and voids correlation** `short_void_correlation` | Correlation of a cashier's short counts and voids per month | – neutral |  |

### Finance

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Budget** `budget_net_sales` | Net sales budget (last year's month × 1.05) | – neutral |  |
| **Variance to budget** `budget_variance` | Net sales above or below budget | ↑ higher |  |
| **Budget attainment** `budget_attainment` | Net sales as a share of budget | ↑ higher | 100 % |
| **Rent** `rent` 🔒 | Store rent | ↓ lower |  |
| **Staff cost** `staff_cost` 🔒 | Store staff cost | ↓ lower |  |
| **Utilities** `utilities` 🔒 | Energy and water | ↓ lower |  |
| **Marketing** `marketing` 🔒 | Marketing spend | – neutral |  |
| **Operating expenses** `opex` 🔒 | Rent, staff, utilities and marketing | ↓ lower |  |
| **Opex % of sales** `opex_pct` 🔒 | Operating expenses as share of net sales | ↓ lower |  |
| **Staff cost % of sales** `staff_cost_pct` 🔒 | Staff cost as share of net sales | ↓ lower |  |
| **Operating profit** `operating_profit` 🔒 | Gross margin minus operating expenses | ↑ higher |  |
| **Operating margin %** `operating_margin_pct` 🔒 | Operating profit as share of net sales | ↑ higher |  |
| **Shrink (cost)** `shrink_cost` 🔒 | Stock lost to theft and loss at cost (P&L write-off line, not in COGS) | ↓ lower |  |
| **Damage (cost)** `damage_cost` 🔒 | Damaged stock written off at cost | ↓ lower |  |
| **Inventory losses % of sales** `loss_cost_pct` 🔒 | Shrink + damage + scrap at cost ÷ net sales (loss cost = `total_loss_cost`, scrap = `scrap_cost`, both also in the Inventory section) | ↓ lower |  |
| **Gross margin after losses** `gross_margin_after_losses` 🔒 | Gross margin − shrink, damage and scrap | ↑ higher |  |
| **Gross margin after losses %** `gross_margin_after_losses_pct` 🔒 | ÷ net sales | ↑ higher |  |
| **Operating profit after losses** `operating_profit_after_losses` 🔒 | Operating profit − shrink, damage and scrap | ↑ higher |  |
| **Operating margin after losses %** `operating_margin_after_losses_pct` 🔒 | ÷ net sales | ↑ higher |  |
| **Store net sales (company P&L)** `company_net_sales` 🔒 | Net sales of all stores (store channel; online in phase 10) | ↑ higher |  |
| **Store operating profit** `store_operating_profit` 🔒 | Profit of all stores after their inventory losses | ↑ higher |  |
| **Rafaksi received** `rafaksi_received` 🔒 | Supplier compensation for price adjustments, by the month the supplier paid | ↑ higher |  |
| **Pre-opening losses** `preopening_loss_cost` 🔒 | Stock of a store lost or expired in a month before it traded (no store P&L row), at cost | ↓ lower |  |
| **Company operating profit** `company_operating_profit` 🔒 | Store operating profit − pre-opening losses − DC scrap (`dc_scrap_cost`, Supply chain) + rafaksi received | ↑ higher |  |
| **Company operating margin %** `company_operating_margin_pct` 🔒 | Company operating profit ÷ store net sales | ↑ higher |  |
| **Rafaksi received % of sales** `rafaksi_pct_of_sales` 🔒 | Rafaksi received ÷ store net sales | ↑ higher |  |
| **Rent per m²** `rent_per_m2` 🔒 | Monthly rent per m² of selling area | ↓ lower |  |
| **Four-wall profit** `four_wall_profit` 🔒 | Store profit inside its four walls: gross margin after losses minus rent, staff, utilities and marketing, before head office costs and depreciation | ↑ higher |  |
| **Four-wall margin %** `four_wall_margin_pct` 🔒 | Four-wall profit ÷ net sales | ↑ higher |  |
| **EBITDA** `ebitda` 🔒 | Profit before depreciation (equals the four-wall profit: the P&L carries no depreciation) | ↑ higher |  |
| **EBITDA margin %** `ebitda_margin_pct` 🔒 | EBITDA ÷ net sales | ↑ higher |  |
| **Depreciation** `depreciation` 🔒 | Straight-line depreciation of the store capex | ↓ lower |  |
| **EBIT** `ebit` 🔒 | EBITDA − depreciation | ↑ higher |  |
| **Capex spend** `capex_spend` 🔒 | Capex of the month (opening fit-outs, refurbishments) | – neutral |  |
| **Occupancy cost** `occupancy_cost` 🔒 | Rent + utilities | ↓ lower |  |
| **Occupancy cost %** `occupancy_cost_pct` 🔒 | Occupancy cost ÷ net sales | ↓ lower |  |
| **Breakeven sales** `breakeven_sales` 🔒 | Operating expenses ÷ gross margin after losses % | – neutral |  |
| **Sales above breakeven** `breakeven_cushion_pct` 🔒 | 1 − breakeven sales ÷ net sales | ↑ higher |  |
| **Capex to date** `capex_invested` 🔒 | Capex of the store up to the latest closed month | – neutral |  |
| **EBITDA, last 12 months** `ebitda_last_12m` 🔒 | EBITDA of the 12 months up to the latest closed month | ↑ higher |  |
| **Payback period** `payback_years` 🔒 | Capex to date ÷ EBITDA of the last 12 months, in years; stores under 12 months of history have a placeholder status, no number | ↓ lower |  |
| **Stores under 12 months** `placeholder_stores` | Stores with capex but too little history for a payback | – neutral |  |
| **Actual expense** `opex_actual` 🔒 / **Budget expense** `opex_budget` 🔒 | Booked operating expenses and their budget, per store, month and category | – neutral |  |
| **Expense variance to budget** `opex_variance` 🔒 | Actual − budget over budgeted rows; positive = overspend | ↓ lower |  |
| **Expense variance %** `opex_variance_pct` 🔒 | Variance ÷ budget | ↓ lower |  |
| **Forecast net sales** `sales_forecast` 🔒 | 3-month run rate: average net sales of the 3 closed months before (placeholder method) | – neutral |  |
| **Forecast vs budget** `forecast_vs_budget` 🔒 | Forecast − budget over budgeted months | ↑ higher |  |
| **Forecast vs budget %** `forecast_vs_budget_pct` 🔒 | ÷ budget | ↑ higher |  |
| **Forecast accuracy** `forecast_accuracy_pct` 🔒 | 1 − Σ\|actual − forecast\| ÷ Σ actual, closed months | ↑ higher |  |
| **DC labour cost (supply chain)** `dc_manpower_cost` 🔒 | DC inbound and outbound labour cost (transport has no cost data) | ↓ lower |  |
| **Supply-chain cost % of sales** `supply_chain_cost_pct` 🔒 | DC labour cost ÷ store net sales | ↓ lower |  |
| **Profit after supply chain** `profit_after_supply_chain` 🔒 | Company operating profit − DC labour cost | ↑ higher |  |
| **Profit after supply chain %** `profit_after_supply_chain_pct` 🔒 | ÷ store net sales | ↑ higher |  |
| **Days inventory outstanding** `dio_days` 🔒 | Average month-end stock at cost (stores + DCs) ÷ COGS per day | ↓ lower |  |
| **DIO of owned stock** `dio_owned_days` 🔒 | Outright store stock only (consignment is the supplier's until sold) | ↓ lower |  |
| **Inventory value** `inventory_value` 🔒 | Average month-end stock value at current unit cost | – neutral |  |
| **Consignment share** `consignment_share_pct` 🔒 | Consignment share of the store stock value | – neutral |  |
| **Cash conversion cycle** `ccc_days_placeholder` 🔒 | DIO − 30 payable days (**placeholder** DPO: no supplier payables in the data) | ↓ lower |  |
| **Gift card liability** `gift_card_liability_balance` 🔒 | Outstanding gift card and store credit balance at month end | – neutral |  |

### Forecasting

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Forecast units** `forecast_units` | Units the model expected to sell | – neutral |  |
| **Forecast error (MAPE)** `forecast_mape` | Average absolute error of the weekly store forecast (weighted MAPE) | ↓ lower | 25 % |
| **Forecast bias** `forecast_bias` | Whether the forecast is too high or too low | – neutral | 0 % |
| **Forecast accuracy** `forecast_accuracy` | One minus the weighted MAPE | ↑ higher | 75 % |
| **Forecast net sales** `forecast_net_sales` | Net sales the forecast units are worth at the store's recent price | – neutral |  |
| **Benchmark error (MAPE)** `benchmark_mape` | Weighted MAPE of last year's number (seasonal naive) on the same weeks | ↓ lower |  |
| **Improvement vs benchmark** `forecast_improvement_pct` | Share of the benchmark's error the model removes | ↑ higher |  |
| **Forecast value added** `forecast_value_added` | WAPE points the model removes against the seasonal-naive forecast | ↑ higher |  |
| **FVA %** `fva_pct` | Forecast value added as a share of the benchmark's error | ↑ higher |  |
| **Tracking signal** `tracking_signal` | Cumulative forecast error in MADs; beyond ±4 = biased | – neutral | 0 |
| **Share of series biased** `biased_share` | Share of series-weeks with a tracking signal beyond ±4 | ↓ lower |  |
| **Biased series** `biased_series` | Series flagged as biased in the selected weeks | ↓ lower |  |
| **Service level (forecast)** `service_level` | Share of series-weeks where the forecast covered demand | ↑ higher |  |
| **Demand covered by forecast** `covered_demand_pct` | Share of actual units the forecast covered | ↑ higher |  |
| **Replenishment accuracy** `replenishment_accuracy` | One minus the weighted error of units shipped to stores against the store forecast | ↑ higher |  |
| **Replenishment bias** `replenishment_bias` | Whether the DC shipped more or less than the store forecast | – neutral |  |

### Retail overview (cross-domain)

| KPI | Definition | Better | Target |
|---|---|---|---|
| **Lost sales % of demand** `lost_sales_pct` | Demand missed because shelves were empty | ↓ lower |  |
| **Stockouts after late deliveries** `late_delivery_stockout_rate` *(planned)* | Stockout rate of store-products whose last delivery was late | ↓ lower |  |
| **Promo margin after markdown** `net_promo_margin` 🔒 *(planned)* | Gross margin of promotions minus promo and markdown cost | ↑ higher |  |
| **Member ATV index** `member_atv_index` *(planned)* | Member ATV versus non-member ATV | ↑ higher |  |
| **Store health score** `store_health_score` | Weighted 0-100 score of eight store components (sales growth vs LY, margin after losses, availability, shrink + scrap, NPS, audits, staffing, cash counts) | ↑ higher |  |
| **Stores below the health target** `stores_below_health_target` | Stores whose health score is under the PLACEHOLDER target | ↓ lower |  |
| **Store days of inventory** `store_dio_days` 🔒 | Month-end store stock at cost in days of COGS (stores only | ↓ lower |  |
| **Shrink + scrap % of sales** `shrink_scrap_pct` | Shrink, damage and scrap at retail as a share of net sales | ↓ lower |  |
| **Understaffing gap** `staffing_gap_pct` | Staff hours short of the required hours | ↓ lower |  |
| **Store audit score** `audit_score` | Average store audit score 0-100 | ↑ higher |  |
| **Critical alerts** `critical_alerts` | Business alerts at critical severity in the last 90 days of data | ↓ lower |  |
| **Alerts, last 7 days** `recent_alerts` | Business alerts (all severities) in the last 7 days of data | ↓ lower |  |
| **Units to order** `units_to_order` | Replenishment suggestion: forecast for next week minus stock on hand minus open orders (open orders spread over categories by forecast) | – neutral |  |
| **Markdown candidates** `markdown_candidates` | Store-products with dead stock (unsold over 90 days) or stock expiring within 30 days, with a suggested discount band (PLACEHOLDER bands) | ↓ lower |  |
| **Dead stock value at cost** `dead_stock_value_at_cost` 🔒 | Cost of stock unsold for over 90 days that is a markdown candidate | ↓ lower |  |
| **Near-expiry value at cost** `near_expiry_value_at_cost` 🔒 | Cost of stock expiring within 30 days that is a markdown candidate | ↓ lower |  |
| **Online share of net sales** `online_share_pct` 🔒 | Online net sales as a share of total net sales (stores + online) | ↑ higher |  |
| **Online contribution** `online_contribution` 🔒 | Online net sales - COGS - estimated pick and pack cost | ↑ higher |  |
| **Company operating profit incl. online** `company_operating_profit_incl_online` 🔒 | Finance company operating profit plus the online contribution | ↑ higher |  |

Targets, health-score weights and alert thresholds of the overview are placeholders in `projects/retail_overview/src/targets/kpi_targets.yml` until the KPI owners agree them.
