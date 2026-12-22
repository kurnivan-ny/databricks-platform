# Data contracts

For: developers who add or read a source table, a gold table or a simulator step. It lists which domain
owns which data, the Neon source tables, the daily simulation loop, the lakehouse naming rules and the access
tags. KPIs are in the [KPI catalog](kpi-catalog.md); gold and semantic tables of each project are in its
README.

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
| **forecasting** | weekly demand forecast per store, channel and category, accuracy | core, sales |
| **retail_overview** | cross-domain KPIs, store health score, alerts, recommendations, company P&L with online (5 gold tables + metric views) | every domain's gold |

Loss prevention is in inventory, customer service in crm, online orders in sales (`channel = 'ONLINE'`) with
their fulfilment in scm. There is no separate `ecom` schema.

## 2. Source contracts (Neon)

Conventions for every table: `created_at` and `updated_at timestamptz` (trigger `pos.touch_updated_at`), an
index on the watermark column, `SELECT` granted to `lakehouse_ro` by the schema's migration. **Load** = how
bronze reads it: *append* = insert-only, watermark `created_at`; *update* = mutable, watermark `updated_at`,
merged on the key. History starts on 2025-01-01. Tables marked **new** or **changed** differ from the original
single-schema `pos` source.

### `mdm` (new schema, owner: core)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `stores` **new** (replaces `pos.stores` as master) | `store_id` | `store_name`, `region`, `city`, `selling_area_m2 int`, `open_date date`, `dc_id`, `is_deleted bool` | update |
| `products` **new** (replaces `pos.products` as master) | `product_id` | `product_name`, `category`, `subcategory`, `brand_id`, `unit_price numeric(12,2)`, `unit_cost numeric(12,2)`, `case_size int`, `is_deleted bool` | update |
| `brands` | `brand_id` | `brand_name`, `supplier_id` | update |
| `suppliers` | `supplier_id` | `supplier_name`, `lead_time_days int`, `reliability numeric(4,3)` (simulator knob, not loaded) | update |
| `distribution_centers` | `dc_id` | `dc_name`, `city`, `regions text[]`, `capacity_units_day int` | update |
| `transporters` | `transporter_id` | `transporter_name`, `cities text[]` | update |
| `calendar` | `date` | `is_holiday bool`, `holiday_name`, `retail_week date`, `is_peak bool` | update |

`pos.stores` and `pos.products` stay as the till's local copy (foreign keys of
`transactions`); the simulator keeps them in sync with `mdm`. Core reads `mdm` only.

### `pos` (owner: sales)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `stores`, `products` | as today | till copy of `mdm` | update |
| `store_traffic` | `store_id, business_date` | `visitors int` | update |
| `web_traffic` **new** | `business_date, source` | `sessions int`, `product_views int`, `add_to_cart int` | update |
| `transactions` **changed** | `txn_id` | + `channel text` (`STORE`/`ONLINE`), + `customer_id` (null = anonymous), + `fulfillment_type` (`DELIVERY`/`CLICK_COLLECT`, online only); `store_id` = selling store (online: fulfilling store or null) | append |
| `transaction_lines` **changed** | `txn_id, line_no` | + `promo_id` (null = none); price is the price on that day from `merch` | append |

### `merch` (new schema, owner: merchandising)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `price_history` | `product_id, valid_from` | `unit_price numeric(12,2)`, `reason` (`LIST`, `MARKDOWN`) | append |
| `promotions` | `promo_id` | `promo_name`, `mechanism` (`PCT_OFF`, `BUY_X_GET_Y`), `discount_pct`, `start_date`, `end_date`, `funding_pct` (supplier share) | update |
| `promotion_items` | `promo_id, product_id, store_id` | `store_id` null = all stores | append |
| `assortment` | `store_id, product_id` | `is_listed bool`, `listed_from`, `delisted_at` | update |

### `crm` (new schema, owner: crm)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `customers` | `customer_id` | `full_name`, `email`, `phone`, `birth_date` (**PII**), `home_store_id`, `city`, `tier` (`BASIC`/`SILVER`/`GOLD`), `joined_at`, `consent_marketing bool`, `is_deleted bool` | update |
| `loyalty_ledger` | `entry_id` | `customer_id`, `txn_id`, `points int` (+earn / −redeem / −expire), `entry_type` | append |
| `campaigns` | `campaign_id` | `name`, `channel` (`EMAIL`/`SMS`), `segment`, `sent_at`, `cost numeric(12,2)` | update |
| `campaign_responses` | `campaign_id, customer_id` | `opened bool`, `converted_txn_id` | append |
| `service_tickets` | `ticket_id` | `customer_id`, `store_id`, `channel`, `reason` (`RETURN`, `COMPLAINT`, `DELIVERY`), `opened_at`, `resolved_at`, `csat int` (1–5) | update |

### `inventory` (owner: inventory, incl. loss prevention)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `stock_movements` **changed** | `movement_id` | `location_id` (store or DC; replaces `store_id`), `product_id`, `movement_type`, `quantity int`, `business_date`, `source_ref`. **Types**: `OPENING`, `SALE`, `RETURN`, `RECEIPT` (now = store GR of an SCM DO, `source_ref = do_id`), `DC_RECEIPT` (supplier GR), `DC_ISSUE` (goods issue), `SHRINK`, `DAMAGE`, `COUNT_ADJ` (new). `SALE`/`RETURN` become **one row per location, product and day** (today: one per POS line) | append |
| `stock_on_hand` **changed** | `location_id, product_id` | `quantity int`, `on_order int` (new), `last_movement_date` | update |
| `stock_counts` **new** | `count_id` | `location_id`, `product_id`, `count_date`, `system_qty`, `counted_qty` | append |
| `lost_sales` **new** | `store_id, product_id, business_date` | `lost_units int` (demand the simulator could not serve because stock was 0) | append |

### `scm` (new schema, owner: scm)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `sla` | `process, step` | `target_hours numeric`, `valid_from` | update |
| `targets` | `dc_id, brand_id, month` | `target_qty`, `output_per_hour`, `budget numeric(14,2)`, `capacity_units` | update |
| `purchase_orders` | `po_id` | `supplier_id`, `dc_id`, `created_at`, `released_at`, `expected_at`, `status` | update |
| `po_lines` | `po_id, line_no` | `product_id`, `po_qty`, `checked_qty`, `received_qty`, `gr_at` | update |
| `inbound_events` | `event_id` | `po_id`, `step` (1 PO created … 8 GR), `event_ts`, `qty` (steps 2, 5, 7) | append |
| `store_orders` (STO) | `sto_id` | `store_id`, `dc_id`, `created_at`, `reason` (`REPLENISH`/`ONLINE`) | update |
| `delivery_orders` (DO) | `do_id` | `sto_id`, `transporter_id`, `eta`, `ata`, `gi_at`, `store_gr_at`, `pod_back_at`, `status` (`OPEN`, `GI`, `IN_TRANSIT`, `PENDING_GR`, `PENDING_POD`, `COMPLETED`), `transport_cost numeric(12,2)` | update |
| `do_lines` | `do_id, line_no` | `product_id`, `ordered_qty`, `picked_qty`, `shipped_qty`, `received_qty` | update |
| `outbound_events` | `event_id` | `do_id`, `step` (1 STO … 8 GI, 9 departure, 10 arrival, 11 GR + POD), `event_ts` | append |
| `fulfillment_orders` | `order_id` (= `pos.transactions.txn_id`) | `fulfilled_from` (`DC`/store), `promised_at`, `picked_at`, `shipped_at`, `delivered_at`, `status` | update |
| `store_feedback` | `feedback_id` | `do_id`, `product_id`, `type` (`SHORTAGE`, `MISMATCH`, `OVER`, `DAMAGED`), `qty` | append |
| `manpower_shifts` | `dc_id, work_date, area, brand_id` | `area` (`INBOUND`/`OUTBOUND`), `hours numeric`, `output_qty`, `cost numeric(12,2)` | append |

### `hr` (new schema, owner: store_ops)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `employees` | `employee_id` | `full_name`, `email`, `phone` (**PII**), `location_id`, `role`, `contract` (`FULL`/`PART`), `hourly_rate numeric(8,2)` (**confidential**), `hired_at`, `left_at` | update |
| `shifts` | `shift_id` | `employee_id`, `location_id`, `work_date`, `planned_start`, `planned_end`, `actual_start`, `actual_end`, `status` (`WORKED`, `ABSENT`, `SICK`), `overtime_hours` | update |
| `trainings` | `training_id` | `employee_id`, `course`, `completed_at` | append |

### `finance` (owner: finance)

| Table | Key | Important columns | Load |
|---|---|---|---|
| `store_expenses` **changed** | `store_id, expense_month, category` | categories `RENT`, `UTILITIES`, `MARKETING` (**`STAFF` removed**: staff cost now comes from `hr` shifts × rate) | update |
| `dc_expenses` **new** | `dc_id, expense_month, category` | `RENT`, `UTILITIES` (labour and transport come from `scm`) | update |
| `sales_budget` | `store_id, budget_month` | `budget_net_sales` | update |

### Phase 12 sources (migrations V010-V021)

New source data for later KPIs. Every table lives in the schema of its owner and follows the
conventions above (`created_at`/`updated_at` with the `pos.touch_updated_at` trigger, an index on
the watermark column, `SELECT` for `lakehouse_ro` by V016, V019 and V021). **Load** is the way bronze should read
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

#### O2O vouchers (V021, schema `crm`)

| Table | Key / grain | Columns | Load |
|---|---|---|---|
| `crm.vouchers` | `voucher_id` | `customer_id`, `campaign_id` (`ONL-APP-10`, `ONL-CART-5`, `STO-RECEIPT-3`, `STO-LOYAL-5PCT`), `issuing_channel` (`STORE`, `ONLINE`), `issuing_store_id` (`S900` online), `voucher_type` (`FIXED`, `PERCENT`), `discount_value` (amount or percent), `max_discount` (cap of a PERCENT voucher), `min_spend`, `issue_date`, `issued_at`, `expiry_date`, `status` (`ACTIVE`, `REDEEMED`, `EXPIRED`) | update |
| `crm.voucher_redemptions` | `voucher_id` (one redemption per voucher) | `txn_id` (the SALE receipt), `business_date`, `redeemed_at`, `redemption_channel` (`STORE`, `ONLINE`), `store_id`, `discount_amount` | append |

* **Forward-only**: both tables are empty until the first simulator run of this version; there is
  no history before that day (a reseed would fill them from the start of the history).
* A member gets a voucher on a store receipt (about 10 %), after an online order (about 15 %) or
  from a Monday app push (25 members); at most one a day. It is valid from the day after the issue
  up to `expiry_date` (14-30 days) and expires the day after (`EXPIRED`). About 15 are issued and 3
  redeemed a day.
* A redemption is on a later SALE receipt of the same member, in either channel
  (`redemption_channel` vs `issuing_channel` gives online to store and store to online), with a
  receipt net of at least `min_spend`. `discount_amount` is **already part of the
  `discount_amount` of that receipt's lines** (lines without `promo_id`, not consignment, so no
  supplier claim): net sales, loyalty points and returns see it without joining the voucher tables.
  `discount_amount` <= `discount_value` (FIXED) or <= `max_discount` (PERCENT).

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

### Size gate

Neon free storage is about 0.5 GB. CI runs a full seed on a throw-away Postgres and fails above 300 MB
(`python -m simulator size --max-full-mb 300`). The source grows about 0.37 MB per simulated day.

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

**Gold and semantic tables of each domain** are listed in its project README:
[core](../projects/core/README.md), [sales](../projects/sales/README.md),
[inventory](../projects/inventory/README.md), [scm](../projects/scm/README.md),
[merchandising](../projects/merchandising/README.md), [store_ops](../projects/store_ops/README.md),
[crm](../projects/crm/README.md), [finance](../projects/finance/README.md),
[forecasting](../projects/forecasting/README.md) and [retail_overview](../projects/retail_overview/README.md).

**Order of the daily PROD batch.** A domain job starts after the domains it reads
([task order](../projects/orchestration/README.md)):

![Orchestrator job flow](diagrams/orchestration-flow.svg)

Same-store sales growth counts **physical stores only** (`channel = 'STORE'`); online orders without a
fulfilling store go to the virtual store `S900 Online`, which is never comparable.

## 5. Access (ABAC)

| Tag | Columns | Effect |
|---|---|---|
| `row_scope = region` | `region` of the tables without a `store_id` column (customer level, location-keyed facts) | users see only their regions |
| `row_scope = store_region` + `row_scope = store` | `region` and `store_id` of `dim_store` and every store-level fact | region users see their regions; a store manager sees only their store(s) |
| `sensitivity = confidential` | costs and profit: `cogs`, `unit_cost`, `gross_margin`, `opex`, `operating_profit`, `stock_value`, `transport_cost`, `manpower_cost`, `labour_cost`, `hourly_rate`, `markdown_cost`, `promo_funding`, `campaign_cost`, and every `*_py` of them | empty without `can_see_cost` |

Personal data (`full_name`, `email`, `phone`, `birth_date` of customers and employees) stays
in bronze: silver leaves those columns out and gold carries only IDs, so dashboards and Genie
never show personal data. There is no `pii` tag; `shared/tests/test_projects.py` fails if a
silver or gold SQL file reads one of those columns.

## Notes on the source: where it differs from the tables above

- `scm.purchase_orders` and `scm.store_orders` name the order time `ordered_at` (not
  `created_at`), because `created_at` is the row-load watermark on every table.
- `inventory.stock_movements` is unique on `(movement_type, source_ref, location_id, product_id)`
  so one delivery order or PO can carry many products with `source_ref = do_id / po_id`.
  `SALE` / `RETURN` use the date as `source_ref`.
- Signs: `OPENING`, `RECEIPT`, `DC_RECEIPT`, `RETURN` are positive; `SALE`, `DC_ISSUE`,
  `SHRINK`, `DAMAGE`, `SCRAP` negative; `COUNT_ADJ` either.
- `scm.store_orders.reason = 'ONLINE'` is not produced; online orders are served directly
  from DC or store stock and every one has a `scm.fulfillment_orders` row.
- `inventory.lost_sales.store_id` is the **selling** store, so lost units of online orders shipped from a DC are booked to `S900`; `fct_inventory_loss_day` (physical stores) leaves them out. Counts: `counted_qty - system_qty` equals the `COUNT_ADJ` movement booked for the line (`source_ref = count_id`); lines are 0 or 1 per store, product and day. `fct_sales_product_day` is not zero-filled (rows only where there was a sale or return).
- **hr and finance.** `hr.shifts` and `hr.employees` also hold DC staff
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
