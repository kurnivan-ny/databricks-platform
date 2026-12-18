# Data contracts

The agreed shape of the connected retail platform: which domain owns which data, what the
Neon source looks like, how one simulated business day flows through it, and what each
domain publishes in the lakehouse. Status: the design of phase 0, kept up to date for the built domains (see
*Deviations in the built simulator* at the end); `crm`, `forecasting` and `retail_overview`
are not built yet.

![Domain map](diagrams/domain-map.svg)

## 1. Domains

| Domain | Owns | Reads from (lakehouse) |
|---|---|---|
| **core** | master data: stores, products, brands, suppliers, DCs, transporters, calendar (`gold.dim_*`) | – |
| **sales** | store and **online** sales (`channel`), traffic, returns | core |
| **merchandising** | prices, promotions, markdowns, assortment | core, sales, inventory, forecasting |
| **crm** | members, loyalty points, campaigns, **customer service** tickets | core, sales |
| **inventory** | stock per location (stores and DCs), movements, **loss prevention** (counts, shrink), lost sales | core, sales |
| **scm** | supplier POs and DC inbound, DC outbound (STO/DO), transport and POD, **e-commerce fulfillment**, DC productivity | core |
| **store_ops** | store and DC staff, shifts, attendance, training, sales per labour hour (source schema `hr`) | core, sales |
| **finance** | P&L per store and DC, budget, working capital | core, sales, inventory, scm, store_ops, merchandising |
| **forecasting** | weekly demand forecast per store and product, accuracy | core, sales |
| **retail_overview** | cross-domain KPIs, store health score, alerts, recommendations, company P&L with online (5 gold tables + metric views) | every domain's gold |

Merged on purpose: loss prevention → inventory, customer service → crm, online orders →
sales (`channel = 'ONLINE'`) with their fulfillment → scm. No separate `ecom` schema.

## 2. Source contracts (Neon)

Conventions for every table: `created_at`, `updated_at timestamptz` (trigger
`pos.touch_updated_at`), indexes on the watermark column, `SELECT` granted to
`lakehouse_ro` by the schema's migration. **Load** = how bronze reads it:
*append* = insert-only, watermark `created_at`; *update* = mutable, watermark `updated_at`,
merged on the key. Rows are estimated for 8 stores, 40 products (50 since phase 12), 3,000 members, 2 DCs and
history from 2025-01-01 (the row counts below are the original design estimates).

Legend: **new** = new table, **changed** = existing table with changes, unmarked = unchanged.

### `mdm` (new schema, owner: core)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `stores` **new** (replaces `pos.stores` as master) | `store_id` | `store_name`, `region`, `city`, `selling_area_m2 int`, `open_date date`, `dc_id`, `is_deleted bool` | update | 8 |
| `products` **new** (replaces `pos.products` as master) | `product_id` | `product_name`, `category`, `subcategory`, `brand_id`, `unit_price numeric(12,2)`, `unit_cost numeric(12,2)`, `case_size int`, `is_deleted bool` | update | 40 |
| `brands` | `brand_id` | `brand_name`, `supplier_id` | update | 3 |
| `suppliers` | `supplier_id` | `supplier_name`, `lead_time_days int`, `reliability numeric(4,3)` (simulator knob, not loaded) | update | 3 |
| `distribution_centers` | `dc_id` | `dc_name`, `city`, `regions text[]`, `capacity_units_day int` | update | 2 |
| `transporters` | `transporter_id` | `transporter_name`, `cities text[]` | update | 3 |
| `calendar` | `date` | `is_holiday bool`, `holiday_name`, `retail_week date`, `is_peak bool` | update | ~900 |

`pos.stores` and `pos.products` stay as the till's local copy (foreign keys of
`transactions`); the simulator keeps them in sync with `mdm`. Core reads `mdm` only.

### `pos` (owner: sales)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `stores`, `products` | as today | till copy of `mdm` | update | 48 |
| `store_traffic` | `store_id, business_date` | `visitors int` | update | 4 K |
| `web_traffic` **new** | `business_date, source` | `sessions int`, `product_views int`, `add_to_cart int` | update | 1.5 K |
| `transactions` **changed** | `txn_id` | + `channel text` (`STORE`/`ONLINE`), + `customer_id` (null = anonymous), + `fulfillment_type` (`DELIVERY`/`CLICK_COLLECT`, online only); `store_id` = selling store (online: fulfilling store or null) | append | 220 K |
| `transaction_lines` **changed** | `txn_id, line_no` | + `promo_id` (null = none); price is the price on that day from `merch` | append | 480 K |

### `merch` (new schema, owner: merchandising)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `price_history` | `product_id, valid_from` | `unit_price numeric(12,2)`, `reason` (`LIST`, `MARKDOWN`) | append | 300 |
| `promotions` | `promo_id` | `promo_name`, `mechanism` (`PCT_OFF`, `BUY_X_GET_Y`), `discount_pct`, `start_date`, `end_date`, `funding_pct` (supplier share) | update | 60 |
| `promotion_items` | `promo_id, product_id, store_id` | `store_id` null = all stores | append | 600 |
| `assortment` | `store_id, product_id` | `is_listed bool`, `listed_from`, `delisted_at` | update | 320 |

### `crm` (new schema, owner: crm)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `customers` | `customer_id` | `full_name`, `email`, `phone`, `birth_date` (**PII**), `home_store_id`, `city`, `tier` (`BASIC`/`SILVER`/`GOLD`), `joined_at`, `consent_marketing bool`, `is_deleted bool` | update | 3 K |
| `loyalty_ledger` | `entry_id` | `customer_id`, `txn_id`, `points int` (+earn / −redeem / −expire), `entry_type` | append | 90 K |
| `campaigns` | `campaign_id` | `name`, `channel` (`EMAIL`/`SMS`), `segment`, `sent_at`, `cost numeric(12,2)` | update | 30 |
| `campaign_responses` | `campaign_id, customer_id` | `opened bool`, `converted_txn_id` | append | 45 K |
| `service_tickets` | `ticket_id` | `customer_id`, `store_id`, `channel`, `reason` (`RETURN`, `COMPLAINT`, `DELIVERY`), `opened_at`, `resolved_at`, `csat int` (1–5) | update | 5 K |

### `inventory` (owner: inventory, incl. loss prevention)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `stock_movements` **changed** | `movement_id` | `location_id` (store or DC; replaces `store_id`), `product_id`, `movement_type`, `quantity int`, `business_date`, `source_ref`. **Types**: `OPENING`, `SALE`, `RETURN`, `RECEIPT` (now = store GR of an SCM DO, `source_ref = do_id`), `DC_RECEIPT` (supplier GR), `DC_ISSUE` (goods issue), `SHRINK`, `DAMAGE`, `COUNT_ADJ` (new). `SALE`/`RETURN` become **one row per location, product and day** (today: one per POS line) | append | 200 K |
| `stock_on_hand` **changed** | `location_id, product_id` | `quantity int`, `on_order int` (new), `last_movement_date` | update | 400 |
| `stock_counts` **new** | `count_id` | `location_id`, `product_id`, `count_date`, `system_qty`, `counted_qty` | append | 5 K |
| `lost_sales` **new** | `store_id, product_id, business_date` | `lost_units int` (demand the simulator could not serve because stock was 0) | append | 10 K |

### `scm` (new schema, owner: scm)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `sla` | `process, step` | `target_hours numeric`, `valid_from` | update | 25 |
| `targets` | `dc_id, brand_id, month` | `target_qty`, `output_per_hour`, `budget numeric(14,2)`, `capacity_units` | update | 200 |
| `purchase_orders` | `po_id` | `supplier_id`, `dc_id`, `created_at`, `released_at`, `expected_at`, `status` | update | 450 |
| `po_lines` | `po_id, line_no` | `product_id`, `po_qty`, `checked_qty`, `received_qty`, `gr_at` | update | 6 K |
| `inbound_events` | `event_id` | `po_id`, `step` (1 PO created … 8 GR), `event_ts`, `qty` (steps 2, 5, 7) | append | 45 K |
| `store_orders` (STO) | `sto_id` | `store_id`, `dc_id`, `created_at`, `reason` (`REPLENISH`/`ONLINE`) | update | 1.2 K |
| `delivery_orders` (DO) | `do_id` | `sto_id`, `transporter_id`, `eta`, `ata`, `gi_at`, `store_gr_at`, `pod_back_at`, `status` (`OPEN`, `GI`, `IN_TRANSIT`, `PENDING_GR`, `PENDING_POD`, `COMPLETED`), `transport_cost numeric(12,2)` | update | 1.2 K |
| `do_lines` | `do_id, line_no` | `product_id`, `ordered_qty`, `picked_qty`, `shipped_qty`, `received_qty` | update | 45 K |
| `outbound_events` | `event_id` | `do_id`, `step` (1 STO … 8 GI, 9 departure, 10 arrival, 11 GR + POD), `event_ts` | append | 13 K |
| `fulfillment_orders` | `order_id` (= `pos.transactions.txn_id`) | `fulfilled_from` (`DC`/store), `promised_at`, `picked_at`, `shipped_at`, `delivered_at`, `status` | update | 20 K |
| `store_feedback` | `feedback_id` | `do_id`, `product_id`, `type` (`SHORTAGE`, `MISMATCH`, `OVER`, `DAMAGED`), `qty` | append | 2 K |
| `manpower_shifts` | `dc_id, work_date, area, brand_id` | `area` (`INBOUND`/`OUTBOUND`), `hours numeric`, `output_qty`, `cost numeric(12,2)` | append | 6 K |

### `hr` (new schema, owner: store_ops)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `employees` | `employee_id` | `full_name`, `email`, `phone` (**PII**), `location_id`, `role`, `contract` (`FULL`/`PART`), `hourly_rate numeric(8,2)` (**confidential**), `hired_at`, `left_at` | update | 150 |
| `shifts` | `shift_id` | `employee_id`, `location_id`, `work_date`, `planned_start`, `planned_end`, `actual_start`, `actual_end`, `status` (`WORKED`, `ABSENT`, `SICK`), `overtime_hours` | update | 50 K |
| `trainings` | `training_id` | `employee_id`, `course`, `completed_at` | append | 500 |

### `finance` (owner: finance)

| Table | Key | Important columns | Load | Rows |
|---|---|---|---|---|
| `store_expenses` **changed** | `store_id, expense_month, category` | categories `RENT`, `UTILITIES`, `MARKETING` (**`STAFF` removed**: staff cost now comes from `hr` shifts × rate) | update | 450 |
| `dc_expenses` **new** | `dc_id, expense_month, category` | `RENT`, `UTILITIES` (labour and transport come from `scm`) | update | 70 |
| `sales_budget` | `store_id, budget_month` | `budget_net_sales` | update | 140 |

Lakehouse (phase 12.4): no new source table. The store P&L adds shrink, damage and scrap cost from
inventory `fct_inventory_loss_day` (write-offs, not in sales COGS; `gross_margin` and `operating_profit`
keep their meaning, `*_after_losses` subtract the losses). `fct_finance_company_month` adds DC scrap
(`fct_inventory_dc_stock_day`) and rafaksi received (`fct_merchandising_supplier_claim`, settled amount by
`settled_month`). Finance runs after inventory, scm, merchandising and store_ops in the daily PROD batch `retail_daily` (see the runbook).

### Phase 12 sources (migrations V010-V020)

New source data for later KPIs. Every table lives in the schema of its owner and follows the
conventions above (`created_at`/`updated_at` with the `pos.touch_updated_at` trigger, an index on
the watermark column, `SELECT` for `lakehouse_ro` by V016 and V019). **Load** is the way bronze should read
it. Rows are for the full seed 2025-01-01 .. 2026-12-10. All new rows of a *day aggregate* are
written once the day is over.

**Changed tables** (new columns are added with `ALTER TABLE`; existing rows keep NULL until the
simulator rewrites them):

| Table | Change |
|---|---|
| `mdm.products` | + `shelf_life_days int` (NULL = does not expire; fresh 3-10, chilled 14-45, packaged 180-540). 19 of 50 products expire. Ten products (`P041`-`P050`) are new, in the new category `Food & Grocery` (bakery, produce, meat, dairy, pantry): fresh 3-7 days, chilled 14-45, packaged 300-540. The nine older packaged beauty and home products keep 180-540. |
| `mdm.brands` | + `is_own_brand bool` (private label: `B03` home, `B04` Meadow Fresh grocery). New brand `B05` and supplier `SUP04` (3 day lead time) serve grocery. |
| `inventory.stock_movements` | new `movement_type` **`SCRAP`**: expired goods thrown away, quantity < 0, one row per location, product and day (`source_ref` = the date). The type CHECK is replaced (V010). |
| `pos.transactions` | + `payment_method` (`CASH`, `DEBIT`, `CREDIT`, `QRIS`, `EWALLET`, and `GIFT_CARD` from V019); online receipts are never `CASH`; a RETURN has the method of the sale it reverses (a refund issued as store credit is paid `GIFT_CARD`). NULL only on receipts written before V012. + (V017) `order_origin` (online SALE: `WEB`, `APP`, `ENDLESS_AISLE`), `ordering_store_id` and `ordering_employee_id` (endless aisle only), `return_channel` (RETURN: `IN_STORE`, `BORIS`, `COURIER`, `NOT_COLLECTED`). NULL on receipts written before V017. |
| `inventory.lost_sales` | + `saved_units` (V017): units of the unmet demand saved by endless aisle orders. **`lost_units + saved_units` = the original unmet demand** of the store, product and day; at least one unit stays lost, so `lost_units` is still > 0. |
| `scm.po_lines` | + `purchase_type` (V018, `OUTRIGHT`/`CONSIGNMENT`): consignment lines carry no cost exposure; the product's terms at the PO date apply. |
| `scm.fulfillment_orders` | click and collect orders never collected end in status `NOT_COLLECTED` (no CHECK on `status`; new value). |

**`inventory`** (owner: inventory)

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `expiry_checks` | `location_id, product_id, check_date`; every Monday, perishable products with stock, stores and DCs | `location_type` (`STORE`/`DC`), `units_expiring_7d`, `units_expiring_30d` (includes the 7 day units), `earliest_expiry_date` | append |

Scrap model: the ledger holds quantities, not batches, so the chance that stock expires comes
from days of cover (stock / 28-day average sales) against the shelf life: it rises for slow
sellers, short shelf life and high cover, and is lower at a DC. Stock never goes below zero
(`StockLedger.remove` clamps), so scrap is always booked against stock that exists.

**`merch`** (owner: merchandising): rafaksi = supplier compensation for price adjustments

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `rafaksi_terms` | `supplier_id, claim_type, valid_from`; one MARKDOWN term per supplier and year | `claim_type` (`PROMO`/`MARKDOWN`), `support_pct`, `valid_to` | update |
| `supplier_claims` | `claim_id`; one row per claim | `supplier_id`, `claim_type`, `promo_id` (PROMO), `product_id` + `price_valid_from` (MARKDOWN: the `valid_from` of the `price_history` MARKDOWN row), `period_start`, `period_end` (the month claimed), `claimed_amount`, `submitted_date`, `status` (`SUBMITTED`, `APPROVED`, `REJECTED`, `SETTLED`), `approved_amount`, `approved_date`, `settled_amount`, `settled_date`, `settlement_method` (`INVOICE_DEDUCTION`, `CREDIT_NOTE`), `reject_reason` (`NOT_IN_AGREEMENT`, `LATE_SUBMISSION`, `DUPLICATE_CLAIM`, `MISSING_PROOF`) | update |
| `competitor_prices` | `price_week, product_id, competitor`; every Monday | `competitor` (`Competitor A/B/C`), `competitor_price` (around our list price: A cheaper, C dearer) | append |
| `otb_plan` | `category, plan_month` | `otb_budget_cost numeric(14,2)`: open-to-buy at cost; actual purchases = `scm.po_lines.po_qty` x product cost | append |

Entitlements: **PROMO** = discount really given on the promotion (returns subtracted) x
`promotions.funding_pct`, per supplier and month (`promotions.funding_pct` stays the PROMO
entitlement). **MARKDOWN** = (list price - price paid) x units sold in the clearance (returns
subtracted) x `rafaksi_terms.support_pct`. Claims for last month are submitted on the 5th to 7th
(one supplier a day); claimed = 85-100 % of the entitlement (the rest is leakage), about 8 %
are rejected, approved = 90-100 % of claimed, settled 15-60 days after approval and now and then
in part. The row is updated on those days, so `settled_amount <= approved_amount <= claimed_amount`
always holds.

Lakehouse (phase 12.3, merchandising): `rafaksi_terms`, `supplier_claims` and `product_terms` are
ingested (update by `updated_at`). The PROMO entitlement reuses `promo_funding` of
`fct_merchandising_promo_product_day` (stores) and applies the same rule to online promoted sales;
the MARKDOWN entitlement is (list - markdown price) x net units x `support_pct`, 0 for consignment
products. Leakage = entitlement - claimed, counted once the month's claims are due (10th of the next
month). All rafaksi amounts are `sensitivity = confidential`.

**`pos`** (owner: sales)

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `voids` | `void_id`; one row per till exception | `store_id`, `business_date`, `void_ts`, `void_type` (`LINE_VOID`, `RECEIPT_CANCEL`, `NO_SALE`, `REFUND_NO_RECEIPT`), `employee_id` (hr, no foreign key), `product_id` (line voids and refunds), `amount` (0 for `NO_SALE`) | append |
| `web_sessions_day` | `business_date, device, source`; written when the day is over | `device` (`MOBILE`, `DESKTOP`, `TABLET`), `sessions`, `product_views`, `add_to_cart` (these three add up to `web_traffic`), `checkouts_started`, `orders` (placed = completed + cancelled), `cancelled_orders` | append |
| `online_order_cancellations` | `order_id` (numbered like the online receipts, never a `transactions` row) | `store_id`, `business_date`, `ordered_at`, `cancelled_at`, `reason` (`CUSTOMER`, `OUT_OF_STOCK`, `PAYMENT_FAILED`), `customer_id`, `fulfillment_type`, `payment_method`, `units`, `order_value` (the basket the customer wanted) | append |

Online orders live in `pos.transactions` (`channel = 'ONLINE'`). A cancelled order has **no
receipt, no stock movement and no `scm.fulfillment_orders` row**, so it is never sold or
fulfilled. About 3 % of orders are cancelled (2.5 % chosen at random, plus stock-outs); an order whose basket the stock cannot serve at
all is cancelled as `OUT_OF_STOCK`. Completed online orders of a day = `orders - cancelled_orders`
of `web_sessions_day` = the day's `ONLINE` `SALE` receipts. A few employees void far more than
the rest (loss-prevention signal).

**`crm`**, **`hr`**, **`scm`** (operations)

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `crm.nps_responses` | `response_id` (`NPS-<txn_id>`); about 1.5 % of sales receipts, same day | `response_date`, `store_id` (S900 for online), `channel`, `txn_id`, `customer_id` (null = anonymous), `score` 0-10 | append |
| `hr.store_audits` | `store_id, audit_month, audit_type`; monthly | `audit_type` (`STORE_STANDARDS`, `SAFETY_COMPLIANCE`, `CLEANLINESS`), `audit_date`, `checklist_items` (40), `failed_items`, `score` 0-100 | append |
| `hr.safety_incidents` | `incident_id`; rare | `location_type` (`STORE`/`DC`), `location_id`, `incident_date`, `incident_type`, `severity` (`NEAR_MISS`, `MINOR`, `MODERATE`, `SEVERE`), `employee_id`, `lost_time_hours` | append |
| `scm.dc_capacity` | `dc_id, capacity_month` | `capacity_units_day` (+15 % in Nov-Dec), `pallet_positions` | append |
| `scm.truck_trips` | `trip_id`; one trip per DC, goods issue day and transporter (more if the load does not fit one vehicle) | `trip_date`, `transporter_id`, `vehicle_type` (`VAN`, `TRUCK_4T`, `TRUCK_8T`), `capacity_units`, `capacity_m3`, `loaded_units`, `loaded_m3`, `stops`, `distance_km` (round trip), `fill_rate` = loaded / capacity units | append |
| `scm.truck_trip_stops` | `trip_id, stop_no` (route order); `do_id` is unique | `do_id`, `store_id`, `units_loaded` = the shipped quantity of the delivery order | append |

`loaded_units` is the sum of its stops and each stop equals `sum(do_lines.shipped_qty)` of its
delivery order, so the trip tables always agree with `scm`.

**`finance`**

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `opex_budget` | `store_id, budget_month, category`; a year at a time | `category` is one of `RENT`, `STAFF`, `UTILITIES`, `MARKETING` (the `store_expenses` categories; the online store has `MARKETING` only), `budget_amount` | append |
| `store_capex` | `capex_id` | `store_id`, `capex_date`, `capex_type` (`OPENING_FITOUT`, `REFURBISHMENT`), `asset_type` (`LEASEHOLD_IMPROVEMENT`, `FIXTURES`, `EQUIPMENT`, `IT_POS`), `amount`, `useful_life_months`. Fit-outs of stores opened before the history are published on the first day with their real dates. | append |
| `depreciation` | `capex_id, depreciation_month` | `store_id`, `amount` (straight line, from the month after the capex date; the last charge takes the rounding), `net_book_value` after the charge | append |

#### Online-to-offline (V017)

* **BORIS** (buy online, return in store): about 35 % of the returns of online orders are made at a
  store. That RETURN keeps `channel = 'ONLINE'` (so the online return rate is unchanged and BORIS
  is a split of it), has `store_id` = the returning store (an order picked by a store comes back
  to that store; a DC order to an open store listing the product), `original_txn_id` = the online
  receipt and `return_channel = 'BORIS'`; the units go back into **that store's** stock (`RETURN`
  movement), not the DC. The other online returns are `COURIER`, store sales returned in store are
  `IN_STORE`.
* **Click and collect not collected**: 4.5 % of click and collect orders are never picked up.
  **The sale is recognised at order time** (the receipt and its stock `SALE` exist, as for every
  online order), so at the pickup deadline (7 days after the order is ready) the whole receipt is
  reversed like a return: a RETURN `<order>-U` with `return_channel = 'NOT_COLLECTED'`, the same
  lines, refunded the way it was paid, and the units go back into the store's stock. The order's
  `scm.fulfillment_orders` row ends `NOT_COLLECTED` at the deadline. Net sales of the month the
  deadline falls in drop by that value.
* **Endless aisle**: 15-25 % of the demand a store shelf could not serve (the `lost_sales`
  logic) is saved: store staff place an online home-delivery order served from the store's DC
  (`order_origin = 'ENDLESS_AISLE'`, `ordering_store_id`, `ordering_employee_id` from `hr`, the
  receipt is `S900`). The saved units leave `lost_units` and are in `saved_units`; they are normal
  online orders for fulfilment and sales. They do not come from web sessions:
  `web_sessions_day.orders - cancelled_orders` = the day's `WEB` and `APP` online SALE receipts.

#### Trading terms and back margin (V018)

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `merch.product_terms` | `product_id, valid_from`; versioned | `purchase_type` (`OUTRIGHT`, `CONSIGNMENT`), `commission_pct` (consignment only, 20-35), `valid_to` (NULL = current). Four consignment lines get +2 points on 2026-01-01 (a second row, the first is closed). | update |
| `merch.supplier_terms` | `supplier_id, year` | `listing_fee_per_sku`, `display_fee_per_promo`, `rebate_threshold` (quarterly purchases at cost), `rebate_pct` (rates rise 5 % a year) | update |
| `merch.supplier_income` | `income_id`; one invoice | `supplier_id`, `income_type` (`LISTING_FEE`, `DISPLAY_FEE`, `VOLUME_REBATE`), `period_start`, `period_end`, `basis_amount`, `rate`, `amount` = `basis_amount x rate`, `invoiced_date`, `status` (`INVOICED`, `SETTLED`), `settled_date`, `settlement_method` (`INVOICE_DEDUCTION`, `CREDIT_NOTE`) | update |
| `inventory.consignment_chargebacks` | `business_date, product_id, movement_type` | `supplier_id`, `movement_type` (`SHRINK`, `DAMAGE`, `SCRAP`), `units`, `amount` at the consignment unit cost | append |

* About a third of the fashion and beauty lines (12 of 32) are **consignment** (konsinyasi);
  Food & Grocery and the own brands are always **outright** (beli putus). The supplier owns
  consignment stock until it is sold: the units stay in the stock ledger (the shelf needs them) but
  are **not owned stock**, so stock value must exclude `CONSIGNMENT` products.
* `unit_cost` for outright products is the purchase cost. For a consignment line it is
  **price paid x (1 - commission)**, so COGS = net sales x (1 - commission) and the gross margin
  is the commission. The master data `unit_cost` of a consignment product is list price x (1 -
  commission) for the same reason.
* Shrink, damage and scrap of consignment products are charged back to the supplier
  (`consignment_chargebacks`); no `MARKDOWN` rafaksi is claimed on them (the supplier sets the
  price); `PROMO` claims still apply.
* **Back margin** = `supplier_income` + settled rafaksi (`supplier_claims`); the two never overlap.
  `LISTING_FEE` per new SKU (basis = SKUs listed in the month: the ten Food & Grocery lines in
  January 2025 and later launches), `DISPLAY_FEE` per promotion of the supplier's products
  started in the month, `VOLUME_REBATE` on the purchases at cost of a quarter above the
  threshold (basis = the part above the threshold; consignment stock is not bought and not
  counted). Monthly invoices are raised on the 5th, rebates on the 10th after the quarter, and
  settled 15-55 days later (the row moves from `INVOICED` to `SETTLED`).

#### Cash and gift cards (V019)

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `pos.cash_counts` | `store_id, business_date, cashier_id`; every cashier on duty, once the day is over | `supervisor_id`, `opening_float` (100), `cash_sales`, `cash_refunds`, `expected_cash` = float + sales - refunds, `counted_cash`, `difference` = counted - expected, `counted_at` | append |
| `pos.gift_cards` | `card_id` | `issued_at`, `issuing_store_id` (`S900` online), `issuing_channel`, `card_type` (`GIFT_CARD`, `STORE_CREDIT`), `initial_value`, `expiry_date` (12 months; store credit 6), `status` (`ACTIVE`, `REDEEMED`, `EXPIRED`) | update |
| `pos.gift_card_ledger` | `entry_id` | `card_id`, `entry_date`, `entry_type` (`ISSUE`, `REDEEM`, `EXPIRE`, `ADJUST`), `amount` signed, `txn_id` | append |

* Receipts carry no cashier: each CASH receipt and cash refund of a store is attributed to one of
  its cashiers on duty by a stable hash, so the rows of a store and day add up **exactly** to the
  `CASH` payments of `pos.transactions` (sales and refunds). Most counts are exact or within
  cents; the cashiers that also have outlier rates in `pos.voids` are short on about half of
  their days. Online has no cash counts.
* A **gift card sale is not a merchandise sale**: it is an `ISSUE` in the ledger (a liability), never
  a `pos.transactions` row, so it is out of net sales. Issuance peaks before Lebaran and in
  December. A redemption pays one whole store receipt (`payment_method = 'GIFT_CARD'`, ledger
  `REDEEM` = the receipt total, `txn_id` = the receipt); never after the expiry date or above the
  balance and at least 8 in value. The day after the expiry date the balance is written off (`EXPIRE`,
  breakage: about 4 % of the cards are never used, small remainders add the rest, about 10 % of the
  value of matured cards). A refund issued as store credit is a RETURN paid `GIFT_CARD` and a
  new `STORE_CREDIT` card (`ISSUE` with the return as `txn_id`). Balance = sum of a card's entries
  is never negative; the outstanding liability = the sum of balances of `ACTIVE` cards.

**Holidays, seasonality and fiscal calendar (migration V020, schema `mdm`).** Both tables are fixed
master data for 2025-01-01 .. 2027-12-31, written once at the start of a run (compared with the
database, so a re-run changes nothing). They are the single source of truth: the simulator's own
demand effects are derived from the `mdm.holidays` rows and the lakehouse should read them too.

| Table | Key | Columns | Load |
|---|---|---|---|
| `mdm.holidays` | `holiday_date, holiday_code` (a date can carry several) | `holiday_name`, `holiday_type` (`RELIGIOUS`, `NATIONAL`, `SHOPPING_EVENT`, `SCHOOL`), `is_store_closed`, `reduced_hours` | full/upsert, 215 rows |
| `mdm.fiscal_calendar` | `date` | `fiscal_year`, `fiscal_quarter`, `fiscal_month`, `fiscal_week`, `fiscal_week_start`, `fiscal_week_end`, `days_in_fiscal_week`, `fiscal_year_weeks`, `is_53_week_year`, `period_454`, `quarter_454`, `period_454_start`, `period_454_end`, `week_of_period_454`, `comparable_date_ly`, `weekday` (1 = Monday), `is_weekend`, `fiscal_week_year` | full/upsert, 1,095 rows |

* **Holiday codes**: `NEW_YEAR`, `IMLEK`, `RAMADAN_START`, `NYEPI`, `IDUL_FITRI` (days 1 and 2, the
  only rows with `is_store_closed`), `IDUL_FITRI_CUTI` (cuti bersama), `GOOD_FRIDAY`, `LABOUR_DAY`,
  `WAISAK`, `ASCENSION`, `PANCASILA`, `IDUL_ADHA`, `ISLAMIC_NEW_YEAR`, `INDEPENDENCE_DAY`,
  `MAULID`, `SHOP_99`, `SHOP_1111`, `SHOP_1212`, `CHRISTMAS_EVE`, `CHRISTMAS`, `CHRISTMAS_CUTI`,
  `NEW_YEARS_EVE`, and the school periods `SCHOOL_HOLIDAY`, `BACK_TO_SCHOOL`,
  `SCHOOL_HOLIDAY_YEAR_END`. Islamic dates are the published ones for 2025-2026 and approximate
  for 2027 (may be a day off). `mdm.calendar.is_holiday` is true on religious and national rows.
* **Demand effects** (multiplicative, normalised so the yearly volume stays about the same):
  Ramadan traffic +3 %; THR window (14 to 7 days before Idul Fitri) +12 %, last week +8 %;
  Idul Fitri days 1-2 stores closed (`pos.store_traffic` 0 visitors, no store receipts, shifts or
  cash counts; online keeps running at about 70 %, and orders placed on a closed day are picked
  after it); cuti bersama 45 % of the traffic; a two week post-Lebaran dip (85 %); payday 25th-5th
  +7 %, 18th-24th -7 %; 12.12 and 11.11 online sessions x3.2 and conversion x1.3, 9.9 x2.2, with a
  3 % store effect; reduced hours days 55 %. Category pick weights: Food & Grocery up in Ramadan
  (x1.4 more in the first 3 days, x1.25 in the last 10 days), fashion x1.3 / x1.8 in the two weeks
  before Idul Fitri, beauty x1.25, back-to-school x1.15 on apparel and footwear.
* **Fiscal calendar rules.** The fiscal year is the calendar year; finance, budgets and opex budgets
  stay monthly by calendar month (`fiscal_month`, `fiscal_quarter` are calendar based). Weeks run
  Monday to Sunday (`fiscal_week_start` = `mdm.calendar.retail_week`, the weekly forecast week).
  **Week 1** is the week containing 1 January when 1 January is Monday to Thursday, otherwise the
  next week; weeks are never split, so the days at the turn of the year carry the
  `fiscal_week_year` of their week (2025-12-29 is week 1 of week-year 2026), while `fiscal_year`
  stays the calendar year (2025) for monthly finance. A year has 52 or 53 weeks (2026 has 53:
  `is_53_week_year`). **4-5-4**: 12 periods, each quarter 4+5+4 weeks (13 weeks); in a 53-week year
  the extra week is appended to period 12 (5 weeks, quarter 4 = 14 weeks). Example: week 5 of 2025
  (2025-01-27) is week 1 of period 2; 2026-12-28 .. 2027-01-03 is week 53, period 12.
  `comparable_date_ly` = same fiscal week and weekday last fiscal year, 364 days back (371 after
  a 53-week year, e.g. 2027-01-04 -> 2025-12-29); it is NULL in week 53.

### Size check (Neon free storage ≈ 0.5 GB)

| | Rows | Avg bytes per row incl. indexes | Size |
|---|---|---|---|
| `pos.transaction_lines` | 480 K | 180 | 86 MB |
| `pos.transactions` | 220 K | 200 | 44 MB |
| `inventory.stock_movements` | 200 K | 170 | 34 MB |
| `crm.loyalty_ledger` + `campaign_responses` | 135 K | 150 | 20 MB |
| `hr.shifts` | 50 K | 220 | 11 MB |
| `scm` (events, lines, orders, fulfillment) | 140 K | 180 | 25 MB |
| everything else | ~50 K | 200 | 10 MB |
| **Total** | **~1.3 M** | | **≈ 230 MB** (~45 % of 0.5 GB) |

Two choices keep it there: daily `SALE`/`RETURN` stock movements per product (instead of one
per POS line, which alone would add ~80 MB) and order-level SCM step logs. **Gate:** the seed
runs on the local Postgres first; `pg_database_size` must stay **≤ 300 MB** before seeding
Neon, otherwise reduce history or members.

## 3. The daily simulation loop

One `tick` = one business day, in this order (the `seed` command runs it for every day since
2025-01-01):

| # | Step | Writes |
|---|---|---|
| 1 | Calendar and master data changes (new store, price list) | `mdm.*`, `pos.stores/products` |
| 2 | Prices, promotions, markdowns active today; assortment changes | `merch.price_history`, `promotions`, `promotion_items`, `assortment`, `competitor_prices`, `otb_plan` |
| 3 | Visitors and web sessions; which members shop today | `pos.store_traffic`, `pos.web_traffic` |
| 4 | Sales: demand from traffic × conversion × promo uplift, **capped by stock on hand**; unmet demand recorded | `pos.transactions`, `transaction_lines`, `voids`, `online_order_cancellations`, `web_sessions_day`, `inventory.lost_sales` |
| 5 | Loyalty, campaign responses, service tickets | `crm.loyalty_ledger`, `campaign_responses`, `service_tickets`, `nps_responses` |
| 6 | Stock movements of the day, shrink and damage, weekly cycle counts | `inventory.stock_movements` (incl. `SCRAP`), `stock_counts`, `stock_on_hand`, `expiry_checks` |
| 7 | Replenishment: stores below the reorder point order up to target (2 weeks of cover), rounded up to `case_size` | `scm.store_orders` |
| 8 | DC outbound: pick, pack, load, GI; transporter delay per city; store GR and POD days later | `scm.delivery_orders`, `do_lines`, `outbound_events`, `store_feedback`, `truck_trips`, `truck_trip_stops`, `inventory.stock_movements` (`DC_ISSUE`, `RECEIPT`) |
| 9 | Online orders fulfilled from DC or store | `scm.fulfillment_orders` |
| 10 | DC inbound: weekly POs per supplier when DC stock is low; supplier delays; receiving steps | `scm.purchase_orders`, `po_lines`, `inbound_events`, `inventory.stock_movements` (`DC_RECEIPT`) |
| 11 | DC labour and store shifts, attendance | `scm.manpower_shifts`, `dc_capacity`, `hr.shifts`, `store_audits`, `safety_incidents` |
| 12 | Month end (or month to date): rent, utilities, marketing; budget for next year | `finance.store_expenses`, `dc_expenses`, `sales_budget`, `opex_budget`, `store_capex`, `depreciation`, `merch.supplier_claims` |

Every step is deterministic per day (seeded random), so a re-run of the same day writes the
same rows (`ON CONFLICT DO NOTHING`).

## 4. Lakehouse contracts

**Naming**

| Layer | Name | Owner |
|---|---|---|
| bronze | `bronze.<domain>_<table>` | the domain |
| silver | `silver.<domain>_<table>` | the domain |
| gold dimensions | `gold.dim_<entity>` | **core only** |
| gold facts | `gold.fct_<domain>_<grain>` | the domain |
| metric views | `semantic.<domain>_metrics` | the domain (`semantic.retail_overview_metrics`: overview) |

**Rules**

* A domain reads its own bronze and silver, and **only `gold.dim_*` and `gold.fct_*`** of
  other domains, never their silver.
* Facts keep keys and additive measures; attributes come from `dim_*` through metric-view
  joins. **Exception:** every fact keeps `region` (added by the builder from `dim_store`),
  because ABAC row filters work per table and a joined dimension does not filter the fact.
* **Last year** is generated by the table builder from a `prior_year` entry in `tables.yml`
  (keys, date column, measures, like-for-like days). No hand-written self-joins, and no
  metric-view window measures: the spike showed they return only the last month for a
  multi-month range.

**Gold per domain**

| Domain | Tables (grain → key) |
|---|---|
| core | `dim_store` (SCD2, with `dc_id`, `is_virtual`, `store_type`), `dim_product` (SCD2, with `subcategory`, `brand_id`, `case_size`, `shelf_life_days`, `is_perishable`, `is_own_brand` = the brand's current flag, not versioned) (both read from `mdm` since phase 3; built with `dim_date`), `dim_brand` (with `is_own_brand`), `dim_supplier`, `dim_dc`, `dim_transporter`, `dim_customer` (pseudonymous, no PII), `dim_date` (`ly_date`, `month_ly`; **phase 13.1**, read from `mdm.fiscal_calendar` and `mdm.holidays`: `fiscal_*`, `period_454`, `comparable_date_ly`, `holiday_name(s)`, `is_holiday`, `is_store_closed`, `is_ramadan`, `is_lebaran`, `is_thr_window`, `is_payday_window`, `is_harbolnas`, `is_school_holiday`, `season`, `lebaran_day_offset`, `lebaran_aligned_date_ly`; all NULL for 2024) |
| sales | `fct_sales_store_day` (store, date, channel), `fct_sales_product_day` (store, product, date, channel); phase 2.2 builds `fct_sales_store_day` (with `channel`, since phase 3), `fct_sales_store_month` and `fct_sales_category_month`. The month facts read the `STORE` channel only (store KPIs and SSSG keep their meaning; online sales stay in the day fact) and are kept to hold the like-for-like last year (`*_py`, same days) and the comparable-store rule (`is_comparable`), which a daily fact cannot express in a metric view |
| merchandising | `fct_merchandising_promo_product_day` (promo, store, product, date: actual vs forecast baseline), `fct_merchandising_price_change` (product, valid_from), `fct_merchandising_assortment_month` (store, product, month), **phase 12.3 (rafaksi):** `fct_merchandising_rafaksi_item` (month, supplier, claim type, promotion or product: entitlement, claimed, approved, rejected, settled, unclaimed, outstanding; amounts confidential), `fct_merchandising_rafaksi_month` (month, supplier, claim type, with `*_py`), `fct_merchandising_supplier_claim` (claim: status, dates, days to settle, ageing bucket; `settled_month` and `settled_amount` give the rafaksi received per month for the finance P&L). **Built (phase 13.4):** `fct_merchandising_product_month` (product, month: sales and margin, sell-through ledger, ABC class, own brand, purchase type, new-product flag), `fct_merchandising_category_month` (category, month: open-to-buy budget, committed and received purchases, halo), `fct_merchandising_competitor_week` (Monday, product, competitor: price ratio, weight, KVI flag), `fct_merchandising_vendor_month` (supplier, month: sales, delivery, rafaksi, supplier income, back margin); `fct_merchandising_price_change` gets elasticity and markdown-window columns, `fct_merchandising_promo_product_day` gets `cogs`, `incremental_margin` and `baselined_promo_cost`. New bronze: `merchandising_competitor_prices` (append), `merchandising_otb_plan`, `merchandising_supplier_terms`, `merchandising_supplier_income` (update by `updated_at`). Reads `fct_scm_inbound_day` and `fct_inventory_stock_day` (gold only) |
| crm | `fct_crm_customer_month` (customer, month: spend, visits, RFM), `fct_crm_campaign` (campaign), `fct_crm_service_ticket` (ticket) |
| inventory | `fct_inventory_stock_day` (store, product, date: stores only; DC stock is `fct_inventory_dc_stock_day`, which also holds DC `scrap_units` and `scrap_cost`), **built (phase 8):** `fct_inventory_loss_day` (store, product, date: shrink, damage, **scrap** (phase 12: `scrap_units`, `scrap_cost` confidential, `scrap_retail`, `received_units`, `is_perishable`), count adjustments, cycle counts, lost sales, in-stock flag; one fact instead of the planned `fct_inventory_adjustment`, `fct_inventory_count` and `fct_inventory_lost_sales_day`, so every KPI has last year on one calendar). **Built (phase 13.3):** `fct_inventory_health_day` (store, product, day: aged stock over 60 / 90 / 180 days, overstock, core-SKU flag, negative stock, sales at cost, `purchase_type`), `fct_inventory_expiry_week` (store, product, weekly check: units expiring in 7 / 30 days, stock on the check day, scrap of the next 7 days; has `region`) and `fct_inventory_dc_expiry_week` (the same for DCs, no region). `fct_inventory_loss_day` gets `purchase_type`. New bronze: `inventory_expiry_checks` (`inventory.expiry_checks`, append by `created_at`) and `inventory_product_terms` (**merch** schema, `product_terms`, ingested by inventory through a per-table `schema` override because merchandising runs after inventory; merchandising ingests the same table as `merchandising_product_terms`) |
| scm | **built (phase 4):** `fct_scm_inbound_day` (dc, supplier, product, PO day), `fct_scm_outbound_day` (dc, store, transporter, order day), `fct_scm_journey_step_day` (process, step, dc, day), `fct_scm_fulfillment_day` (location, type, order day), `fct_scm_productivity_day` (dc, area, brand, day). Planned order-level grains (PO line, DO, order) became **day grains** so last year can be compared; the order grain stays in silver. DC stock: `fct_inventory_dc_stock_day` (inventory project), read by the scm metric view `scm_dc_stock_metrics` |
| store_ops | **built (phase 7):** `fct_store_ops_shift_day` (store, role, day), `fct_store_ops_labour_location_day` (store, day: labour hours and cost next to net sales, receipts and traffic from `fct_sales_store_day`), `fct_store_ops_headcount_month` (store, month). The planned employee-level grain is **not built**: gold stays at store/role level so no person is identifiable |
| finance | `fct_finance_store_month` (store, month: full P&L; **phase 12.4:** shrink, damage and scrap cost, `inventory_loss_cost`, `gross_margin_after_losses`, `operating_profit_after_losses`, all confidential), **`fct_finance_company_month`** (month: store P&L rolled up, pre-opening store losses, DC scrap, rafaksi received, `company_operating_profit` = store operating profit − pre-opening losses − DC scrap + rafaksi received; no region, all values confidential) |
| forecasting | **built (phase 9):** `fct_forecasting_week` (as-of week, store, channel, category, target week; one block per run, with model version), `fct_forecasting_accuracy_week` (store, channel, category, target week, horizon) with `tracking_signal` (cumulative error ÷ MAD per series and horizon) and `is_biased` (|TS| > 4) added in phase 13.9. Planned `fct_forecast_product_week` became store × channel × category × week (category from `dim_product`); the target is demand = `fct_sales_product_day.units_sold` + `fct_inventory_loss_day.lost_units`; product grain is not built |
| finance (phase 13.8) | **built:** `fct_finance_opex_budget_month` (store, month, category: budget vs actual), `fct_finance_store_payback` (store: capex to date, EBITDA of the last 12 months, payback), `fct_finance_forecast_month` (store, month: 3-month run-rate forecast, actual, budget), `fct_finance_working_capital_month` (month: month-end stock by purchase type, gift card liability, COGS; company level); `fct_finance_store_month` adds `depreciation` and `capex_spend`, `fct_finance_company_month` adds `dc_manpower_cost` (scm gold) and `company_profit_after_supply_chain`. New bronze: `finance_opex_budget`, `finance_store_capex`, `finance_depreciation` (insert-only, append by `created_at`). Reads inventory `fct_inventory_health_day`, sales `fct_sales_giftcard_day`, scm `fct_scm_productivity_day` gold only. All money confidential |
| store_ops (phase 13.7) | **built:** `fct_store_ops_staffing_hour` (store, day, trading hour: scheduled / present / required staff hours and under / overstaffed flags; reads sales' `fct_sales_store_hour`), `fct_store_ops_audit_month` (store, audit type, month), `fct_store_ops_safety_month` (store or DC, month, zero-filled, with store hours worked), `fct_store_ops_safety_type_month` (location, month, type, severity), `fct_store_ops_cash_cashier_month` (store, cashier id, month: cash counts, over/short (confidential) and the cashier's voids from sales' `fct_sales_void_cashier_day`). New bronze: `store_ops_store_audits`, `store_ops_safety_incidents` (hr) and `store_ops_cash_counts` (**pos** schema, ingested by store_ops through a per-table `schema` override in `sources.yml`; sales does not ingest it), all insert-only (append by `created_at`) |
| scm (phase 13.6) | **built:** `fct_scm_order_cycle` (one row per PO and DO: milestone hours and cycle hours; region on outbound rows), `fct_scm_dc_capacity_day` (DC, working day: units handled vs capacity, days over 90 / 100 %), `fct_scm_truck_trip_day` (DC, transporter, vehicle type, day), `fct_scm_replenishment_week` (store, category, week: shipped units; read by forecasting), `fct_scm_online_cost_month` (DC, month: estimated pick and pack cost, confidential). New bronze: `scm_dc_capacity`, `scm_truck_trips`, `scm_truck_trip_stops` (update, merged on the key). scm reads sales' `fct_sales_store_day` (S900 online units and receipts) for the online cost estimate; forecasting reads `fct_scm_replenishment_week` |

**Calendar (phase 13.1).** core ingests `mdm.holidays` and `mdm.fiscal_calendar` (overwrite, small) and
joins them into `dim_date`; a column is NULL for the 2024 rows because the source starts on 2025-01-01.
Fiscal year = calendar year, weeks Monday-Sunday (`fiscal_week_year` at New Year), 4-5-4 periods.
`lebaran_day_offset` (-45..+21 from Idul Fitri day 1) and `lebaran_aligned_date_ly` (same offset last year;
NULL for 2025) give holiday-aligned YoY next to the same-weekday `comparable_date_ly`. `season` is
LEBARAN (offset 0-7), POST_LEBARAN (8-21), RAMADAN, HARBOLNAS, DECEMBER or NORMAL. Details: `projects/core/README.md`.

**Phase 13.2 sales sources.** Ingested into bronze `sales_pos_*`, silver `sales_*` (merge on keys):
`voids` (append, `void_id`), `web_sessions_day` (append, `business_date, device, source`; written once
when the day is complete), `online_order_cancellations` (append, `order_id`; reasons CUSTOMER,
OUT_OF_STOCK, PAYMENT_FAILED), `gift_cards` (update, `card_id`; balance and status change) and
`gift_card_ledger` (append, `entry_id`; insert-only ISSUE, REDEEM, EXPIRE, ADJUST). Transactions
also carry `payment_method`, `order_origin`, `ordering_store_id`, `ordering_employee_id` and
`return_channel`, which flow through silver. `pos.cash_counts` belongs to store_ops (13.7).
Gold facts (all with `region`, region row scope): `fct_sales_store_hour`, `fct_sales_basket_month`,
`fct_sales_basket_category_month`, `fct_sales_basket_pair_month`, `fct_sales_payment_day`,
`fct_sales_void_day`, `fct_sales_void_cashier_day`, `fct_sales_web_day` (no store, no region),
`fct_sales_online_day`, `fct_sales_o2o_day`, `fct_sales_giftcard_day`, `fct_sales_calendar_day`.

**Orchestrator `retail_daily`** (bundle `orchestrator`, `run_job` tasks; each domain job also
runs alone). At most 3 tasks run at once (Free Edition allows 5):

```text
core ──┬──▶ sales ──┬──▶ inventory ──┐
       │            ├──▶ crm ────────┤
       │            └──▶ forecasting ┴──▶ merchandising ──┐
       ├──▶ scm ──────────────────────────────────────────┼──▶ finance ──▶ governance ──▶ retail_overview
       └──▶ store_ops ────────────────────────────────────┘
```

Each domain job starts with a freshness check: the gold tables it reads must be updated
today, otherwise it stops with a clear message instead of building on stale data.

## 5. Access (ABAC)

| Tag | Columns | Effect |
|---|---|---|
| `row_scope = region` | `region` of the tables without a `store_id` column (customer level, location-keyed facts) | users see only their regions |
| `row_scope = store_region` + `row_scope = store` | `region` and `store_id` of `dim_store` and every store-level fact (40 tables) | region users see their regions; a store manager sees only their store(s) |
| `sensitivity = confidential` | costs and profit: `cogs`, `unit_cost`, `gross_margin`, `opex`, `operating_profit`, `stock_value`, `transport_cost`, `manpower_cost`, `labour_cost`, `hourly_rate`, `markdown_cost`, `promo_funding`, `campaign_cost`, and every `*_py` of them | empty without `can_see_cost` |

Personal data (`full_name`, `email`, `phone`, `birth_date` of customers and employees) stays
in bronze: silver leaves those columns out and gold carries only IDs, so dashboards and Genie
never show personal data. There is no `pii` tag; `shared/tests/test_projects.py` fails if a
silver or gold SQL file reads one of those columns.

## Decisions and open questions

1. **Decided:** same-store sales growth counts **physical stores only** (`channel = 'STORE'`).
   Online orders without a fulfilling store go to the virtual store `S900 Online`, which is
   never comparable.
2. **Decided:** forecasting trains and scores **weekly**.
3. **Decided:** business users are granted only `semantic` (checked in PROD with a second
   account in phase 2.3); `gold` is revoked from them.

## Deviations in the built CRM project (phase 6)

- `dim_customer` is built by `crm`, not `core`: a project ingests one Neon schema and core's
  job reads only `mdm`. It stays pseudonymous (no name, e-mail, phone or birth date); it moves
  to core together with its ingestion when core can read a second schema.
- Personal data stays in bronze: `silver.crm_customers` carries no `full_name`, `email`,
  `phone` or `birth_date` (no `pii` tag is needed).
- `sales` adds `fct_sales_member_txn` (one row per member receipt), so crm reads sales gold only.
- crm facts differ from the plan: `fct_crm_customer_month` (customer, month: sales, visits,
  points; RFM scores are not built), `fct_crm_store_month` (member vs total sales),
  `fct_crm_campaign` and `fct_crm_campaign_month` (campaign results), `fct_crm_service_month`
  (tickets per store, month, channel, reason; month grain for last year).
- Campaign results exist when the 7-day window closes. Attributed sales are not incremental.

## Deviations in the built simulator

- `scm.purchase_orders` and `scm.store_orders` name the order time `ordered_at` (not
  `created_at`), because `created_at` is the row-load watermark on every table.
- `inventory.stock_movements` is unique on `(movement_type, source_ref, location_id, product_id)`
  so one delivery order or PO can carry many products with `source_ref = do_id / po_id`.
  `SALE` / `RETURN` use the date as `source_ref`.
- Signs: `OPENING`, `RECEIPT`, `DC_RECEIPT`, `RETURN` are positive; `SALE`, `DC_ISSUE`,
  `SHRINK`, `DAMAGE`, `SCRAP` (phase 12) negative; `COUNT_ADJ` either.
- `scm.store_orders.reason = 'ONLINE'` is not produced; online orders are served directly
  from DC or store stock and every one has a `scm.fulfillment_orders` row.
- Merchandising (phase 5): `fct_merchandising_sales_day` (store, product, day: promotion and markdown sales, closing stock, `*_py`) is added next to the three planned facts, because promo share, markdown % and GMROI need every sales day and last year. `fct_merchandising_price_change` is price-list level (no store, so no `region`). The tables use the project name as prefix (`merchandising_`, `fct_merchandising_`). Sales are read from `gold.fct_sales_product_day` (STORE channel: units, gross, discounts, returns, net sales, cogs, `promo_*`), never from sales silver; net sales and cogs are net of returns, as in the sales project. List-price sales and markdowns are approximated as units sold × the list price in force (price history) against the average price charged; promo funding = promo discounts × the funding % of the calendar promotion (deepest discount when promotions overlap). The promotion fact has one row per store, product and day and the baseline is a 28-day average until the forecast arrives (`forecast_baseline_units`).
- Phase 8: `inventory.lost_sales.store_id` is the **selling** store, so lost units of online orders shipped from a DC are booked to `S900`; `fct_inventory_loss_day` (physical stores) leaves them out. Counts: `counted_qty - system_qty` equals the `COUNT_ADJ` movement booked for the line (`source_ref = count_id`); lines are 0 or 1 per store, product and day. `fct_sales_product_day` is not zero-filled (rows only where there was a sale or return).
- **Phase 7 (hr, store_ops, finance).** `hr.shifts` and `hr.employees` also hold DC staff
  (`location_id` is a DC); store_ops joins them out (DC labour is `scm.manpower_shifts`).
  `hr` has no `is_deleted`: a leaver keeps the row with `left_at`. `hr.trainings` has no hours,
  so the KPI is trainings per employee. `finance.store_expenses` **still has the `STAFF` rows**
  (the simulator is unchanged; the contract's table above shows the end state): finance excludes
  them from the P&L, takes staff cost from `fct_store_ops_labour_location_day` (hours worked + 0.5
  x overtime, times the hourly rate) and reconciles the two per store and month in
  `quality_checks`. Silver `store_ops_employees` omits the personal columns instead of masking
  them, so no `sensitivity = pii` tag is needed for it (`hourly_rate` is tagged confidential).
- The virtual online store `S900` has NULL region, city, area and DC; the DCs `DC01` and `DC02`
  exist only in `mdm.distribution_centers`.
