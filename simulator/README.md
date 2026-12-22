# Retail OLTP simulator

One deterministic daily loop that writes every retail domain of `docs/data-contracts.md`
(`mdm`, `pos`, `merch`, `crm`, `inventory`, `scm`, `hr`, `finance`) into Postgres (Neon).
It replaces the sales-only `sales.oltp` package.

```text
NEON_DATABASE_URL=... python -m simulator migrate
NEON_DATABASE_URL=... python -m simulator seed --start-date 2025-01-01 [--now 2026-12-11T00:00]
NEON_DATABASE_URL=... python -m simulator tick  [--now ...]
NEON_DATABASE_URL=... python -m simulator size        # pg_database_size and rows per table
```

Install: `pip install -r simulator/requirements.txt`. Tests: `pytest simulator`
(integration tests need `PG_TEST_URL=postgresql://postgres@localhost:5433/postgres`).

## How it works

* `seed` = migrate + every day from `--start-date` (default 2025-01-01) up to now. On a database
  that already has days it resumes at the last day, like `tick`.
* `tick` = migrate + the last written day again + days up to now. Today's receipts appear
  gradually (only those with a timestamp up to now); day aggregates (stock movements, lost
  sales, shifts, campaign responses) are written once the day is over (`ctx.complete`).
* One day = the 12 steps of the contract, in `simulator/steps/` (`STEPS` registry). Every
  random stream is seeded by (day, step, part), so a re-run writes the same rows:
  insert-only tables `ON CONFLICT DO NOTHING`, mutable tables update only when a value differs.
* Days are written in batches of 31 per transaction (`engine.run_days`).
* The **World** (`world.py`) is loaded from the database as of the first day of the run
  (stock ledger, loyalty balances, open tickets, month totals, ...). Everything else is a pure
  function of the day (`schedule.py`, `people.py`, `campaigns.py`, `demand.py`).
* Migrations are a **clean V001-V009 set** (`simulator/sql`), not a continuation of the old
  `sales.oltp` V001-V005, because Neon is re-seeded. Drop the old schemas and
  `public.schema_migrations` once before the first run. `lakehouse_ro` grants are in V009; if
  the role does not exist the migration warns and skips them.

## Decisions

* `S900 Online` is a virtual store: `is_virtual = true`, region/city/area NULL, `dc_id` NULL.
  Online orders have `channel = 'ONLINE'`; `store_id` is the fulfilling store (click and
  collect, or ship from store) or `S900` (from a DC). DC ids (`DC01`, `DC02`) exist only in
  `mdm.distribution_centers`.
* PO and STO creation time is `ordered_at` (the contract's `created_at` clashes with the row
  insert time every table has).
* `finance.store_expenses` keeps `STAFF` until phase 7: worked hours x hourly rate plus
  overtime (x1.5) from `hr.shifts`.
* History starts 2025-01-01 (about 710 days up to 2026-12-10).

## Phase 12 sources (V010-V021)

Source data for the next KPIs, all written inside the existing steps (no new step):

* **Scrap** (step 6, `perishables.py`): 19 of 50 products have a `shelf_life_days` (the ten new
  `Food & Grocery` products P041-P050 plus nine older packaged beauty and home ones); expired stock
  leaves as `SCRAP` movements (chance from days of cover and shelf life, never below zero) and
  every Monday `inventory.expiry_checks` lists what is about to expire.
* **Rafaksi** (step 12, `rafaksi.py`): monthly supplier claims for promotion funding and
  markdowns (`merch.supplier_claims`, a row that moves SUBMITTED, APPROVED or REJECTED, SETTLED),
  with `merch.rafaksi_terms` for the markdown share. The month's discount and markdown value is
  kept in the World and rebuilt from the receipts on resume.
* **Sales and online** (steps 3-5, `sales_ext.py`): `payment_method` on receipts, `pos.voids`,
  `pos.web_sessions_day` and `pos.online_order_cancellations` (cancelled orders are never
  receipts, stock movements or fulfilment orders), `crm.nps_responses`.
* **Merchandising** (step 2, `planning.py`): `merch.competitor_prices` (weekly, three fictional
  competitors), `merch.otb_plan`, `mdm.brands.is_own_brand`.
* **Operations** (steps 8 and 11, `ops.py`, `trucks.py`): `hr.store_audits`,
  `hr.safety_incidents`, `scm.dc_capacity`, `scm.truck_trips` and `truck_trip_stops` (delivery
  orders of one DC, day and transporter on trucks, loads equal the shipped quantities).
* **Finance** (step 12, `capex.py`): `finance.opex_budget`, `store_capex`, `depreciation`.

* **Online-to-offline** (step 4, `o2o.py`): BORIS returns (`return_channel`, stock back into the
  returning store), click and collect orders never collected (the receipt is reversed at the
  7 day deadline, `scm.fulfillment_orders` ends `NOT_COLLECTED`) and endless aisle orders
  (`order_origin`, saved units in `inventory.lost_sales.saved_units`).
* **Trading terms** (`terms.py`): consignment vs outright (`merch.product_terms`; consignment
  `unit_cost` = price paid x (1 - commission), chargebacks of shrink/damage/scrap, no markdown
  rafaksi) and back margin (`merch.supplier_terms`, `supplier_income`: listing and display fees,
  quarterly volume rebate).
* **Cash and gift cards** (step 4, `cash.py`, `giftcards.py`): `pos.cash_counts` per cashier and
  day (adds up to the CASH payments), `pos.gift_cards` and `pos.gift_card_ledger` (sales are not
  net sales, redemption is payment method `GIFT_CARD`, breakage on expiry).
* **O2O vouchers** (steps 4 and 5, `vouchers.py`, V021): `crm.vouchers` (issued to members from
  store receipts, online orders and a Monday app push; ACTIVE, REDEEMED or EXPIRED) and
  `crm.voucher_redemptions` (one per redeemed voucher, with the receipt, channel and amount).
  About 15 vouchers are issued and 3 redeemed a day; the amount is added to the line discounts of
  the receipt (promo-free, non-consignment lines), so net sales stay equal to the sum of the lines.
  Forward-only: nothing is backfilled, the tables fill from the first run of this version on.

Everything is deterministic per (day, step, part); streams of the earlier steps are untouched,
so only the stock and sales that scrap, cancellations and the ten new products change.
Columns and tables are in `docs/data-contracts.md` (section *Phase 12 sources*).
* **Indonesian seasonality** (`holidays.py`, `fiscal.py`, V020): `mdm.holidays` (215 rows) and
  `mdm.fiscal_calendar` (1,095 rows, Monday weeks, 4-5-4 periods, `comparable_date_ly`) are
  written by step 1 and are the only calendar: Ramadan, THR, Lebaran closures (no store receipts,
  shifts or cash counts, online keeps working), payday, 12.12 / 11.11 / 9.9 online spikes and
  category effects are all derived from them and normalised to keep the yearly volume.
