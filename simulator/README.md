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

## Interface for part B (steps 6-10)

Write rows with `ctx.out` (`out.insert(table, row)` for insert-only tables, `out.upsert(...)`
for mutable ones; column order in `simulator/tables.py`). Random numbers: `ctx.rng(step, *parts)`.
State: `ctx.world`. Hand-over from step 4: `ctx.data.online_orders` (online SALE `Txn`s:
`stock_location` = DC id or store id whose stock was already taken, `fulfillment_type`,
`store_id` = fulfilling store or `S900`).

**Stock ledger** `ctx.world.ledger` (`simulator/ledger.py`), one balance per (location, product);
location = store id (`S001`) or DC id (`DC01`). **Signs: + into stock, - out of stock**:
OPENING +, RECEIPT +, DC_RECEIPT +, RETURN +, SALE -, DC_ISSUE -, SHRINK -, DAMAGE -,
COUNT_ADJ +/-.

| Call | Use |
|---|---|
| `on_hand(loc, product)`, `has(...)`, `avg_daily_sales(loc, product)` (28-day mean) | read |
| `sell(loc, product, qty) -> granted` | step 4: capped by stock |
| `restock_return(loc, product, qty)` | step 4: RETURN |
| `receive(loc, product, qty>0, type, source_ref)` | OPENING, RECEIPT (`do_id`), DC_RECEIPT (`po_id`), COUNT_ADJ |
| `remove(loc, product, qty>0, type, source_ref) -> removed` | DC_ISSUE (`do_id`), SHRINK, DAMAGE, COUNT_ADJ; never below 0 |
| `on_order[(loc, product)]` | part B maintains; written to `stock_on_hand.on_order` |

`source_ref` must be unique per movement type (it is the idempotency key). SALE and RETURN
are aggregated to one row per location, product and day by `steps.s06_stock.persist`, which
writes movements, `stock_on_hand` and `lost_sales`. It is safe to call repeatedly; the engine
calls it again after step 12, so steps 7-10 only need `receive` / `remove`.

Stubs (marked `# PART B`): step 6 shrink/damage/counts, step 7 (`s07_replenish`: weekly
Sunday top-up out of thin air with `STUB-...` receipts; delete it), steps 8, 9, 10, and DC
labour in `s11_labour.run_dc_labour` (DC employees already exist in `hr.employees`; their
`hr.shifts` are not written). All `scm.*` tables and `inventory.stock_counts` exist and have
column specs in `tables.py`.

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
