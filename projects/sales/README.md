# sales project

Retail sales and store-performance analytics on a simulated point-of-sale database (Neon
PostgreSQL), ingested over JDBC.

* **Bundle:** `sales`, with targets `dev` (catalog `dev`, folder
  `/Workspace/databricks-platform/dev/sales`) and `prod` (catalog `prod`, folder
  `/Workspace/databricks-platform/prod/sales`).
* **Job `sales_daily`** (`[dev] sales_daily` in dev): serverless, run by `retail_daily` after `core_daily` (own 06:00 schedule paused). It runs
  these tasks in order:
  1. `ingest_neon`: JDBC copy of the Neon `pos` tables into bronze (DEV: frozen copy of
     PROD bronze)
  2. `build_silver`
  3. `dq_silver`: DQX rules on bronze (report-only) and silver; an **enforced** silver rule
     that fails stops the job here, before gold
  4. `build_gold`
  5. `data_quality`: DQX rules on gold (enforced ones fail the job), beside
     `publish_metric_views`
  6. `publish_metric_views`
  7. `quality_checks`
* **Dashboard `Sales & Store Performance`** (`[dev] …` in dev): pages *Sales*, *Store
  performance*, *Online*, *Hours & baskets*, *Calendar & seasons*, *Payments & voids*, *Omnichannel* and *About*, built on the metric views. Each KPI card shows CY, LY and change %
  (green/red by direction, inverted for return and discount rate). One global filter panel
  (month, region, store, store type; store type applies to the store pages) applies to every page; the month filter defaults to the
  last 3 complete months. See [how the dashboard is built](../../docs/how-it-works.md#how-the-dashboard-is-built).

* **Genie space `Sales Assistant`** (`[dev] …` in dev): ask the metric views questions in
  plain language ("net sales by region last month", "which store grew fastest?"). Defined
  in `genie/sales_assistant.geniespace.json` (instructions, example SQL, sample questions;
  `__CATALOG__` tokens rendered per target like the dashboard). Genie queries run as the
  person asking, so the ABAC region filter and cost mask apply. Everyone has `CAN_RUN`.

**Source system.** A simulated retail business in Neon (`simulator/`, workflow
`oltp-simulator.yml`): `pos` (stores, products, transactions, lines, traffic) is the main
source here; the same database also holds `mdm`, `merch`, `crm`, `inventory`, `scm`, `hr` and
`finance` for the other projects. Neon has one branch, `main`; both the `dev` and `prod`
catalogs read it with the read-only `lakehouse_ro` login in secret scope `neon-prod`. See
[the runbook](../../docs/runbook.md#neon-oltp-source-sales).

**Ingestion** (`src/ingestion/sources.yml`, run by `platform_common.ingestion`): one entry per
source table with its load type. Every bronze row carries `_ingested_at`, `_run_id` and
`_source`. Runs, watermarks and schema changes are logged in `<catalog>.ops`
(`ingestion_runs`, `ingestion_watermarks`, `schema_changes`). See
[the runbook](../../docs/runbook.md#jdbc-ingestion-sales) for full refreshes and failures.

| Layer | Tables | Write mode |
|---|---|---|
| bronze | `sales_pos_transactions`, `sales_pos_transaction_lines` | **append**: new rows by `created_at`, insert-only on keys |
| bronze | `sales_pos_store_traffic` | **update**: changed rows by `updated_at`, merged on keys |
| bronze | `sales_pos_voids`, `sales_pos_web_sessions_day`, `sales_pos_online_order_cancellations`, `sales_pos_gift_card_ledger` | **append** (phase 13.2) |
| bronze | `sales_pos_gift_cards` | **update** (balance and status change) |
| silver | `sales_transaction_lines`, `sales_store_traffic` | merge on keys (rejects to `ops.quarantine`) |
| gold | `fct_sales_store_day`, `fct_sales_store_month`, `fct_sales_category_month` | replace |
| gold | `fct_sales_product_day` (store, product, day, channel), `fct_sales_channel_month` (store, month, channel) | replace (phase 8) |
| semantic | metric views `sales_store_metrics`, `sales_category_metrics`, `sales_channel_metrics` | `CREATE OR REPLACE VIEW … WITH METRICS` (published by the platform) |

Stores and products belong to the [core project](../core/README.md). Sales reads
`gold.dim_store` and `gold.dim_product` (current version) and the metric views join
`dim_store` for region, city and store name. The month facts stay because they hold the
like-for-like last year (`*_py`, same calendar days) and the comparable-store flag, which a
daily fact cannot express in a metric view. The old tables (`sales_store_daily`, ...,
`silver.sales_stores`, ...) are no longer built and not yet dropped: they are listed in the
commented `retire:` block of `tables.yml` for phase 2.3.

**Channels (phase 3).** Receipts carry `channel` (`STORE`/`ONLINE`), `customer_id`,
`fulfillment_type`, and lines `promo_id`. An online order without a fulfilling store books to
the virtual store `S900 Online`. `fct_sales_store_day` has one row per store, day and channel;
the month facts and so every store KPI (sales per m2, conversion, ATV, same-store sales
growth) read the `STORE` channel only, and virtual stores are never comparable.

**Online / omnichannel (phase 8).** `fct_sales_channel_month` holds the `STORE` and `ONLINE`
channels side by side per store and month (with click-and-collect receipts and like-for-like last
year), and the metric view `sales_channel_metrics` adds online net sales, online share of net
sales, online orders, online AOV, click and collect share and online return rate. The dashboard
page *Online* shows them; it follows the month, region and store filters. Orders shipped from a
DC book to `S900 Online`, which has no region, so a region-restricted user does not see them.
`fct_sales_product_day` (store, product, day, channel; rows only where something sold) is the
product-level source for inventory (lost sales % of demand) and merchandising. Flow:
[loss prevention and online flow](../../docs/diagrams/loss-and-online-flow.svg).

**Phase 13.2 (hours, baskets, payments, voids, omnichannel, gift cards, calendar).** Five new
sources (`voids`, `web_sessions_day`, `online_order_cancellations`, `gift_cards`,
`gift_card_ledger`; `cash_counts` is store_ops) and twelve facts (list in
[data contracts](../../docs/data-contracts.md)). Design choices:

* Hourly facts are per store, day and hour (physical stores, from the receipt time), not per
  product, to stay small; there is no hourly traffic. store_ops reuses the fact for staffing gaps.
* Basket facts are monthly at category level; all 15 category pairs are kept per region and month.
* Voids are not tied to receipts of a cashier, so there are two facts: store-day (void rate) and
  employee-day (outlier ranking).
* Gift card or store credit sales are never net sales; `GIFT_CARD` is a payment method (a
  redemption). The balance is kept per issuing store, with `is_latest` and `is_month_end` snapshots.
* BORIS = online order returned in a store; uncollected click & collect orders are reversed as
  returns at the deadline; endless-aisle orders book to the ordering store.
* Lebaran-aligned YoY (`fct_sales_calendar_day`) uses `dim_date.lebaran_aligned_date_ly` inside the
  Ramadan and Lebaran window, else `comparable_date_ly`; the existing `_py` measures are unchanged.
* Reconciliations in `src/sales/checks.py`: hourly = store-day totals, payment mix = net sales,
  gift card ledger = balance, cancelled orders never in sales, O2O counts = silver.
* Dashboard pages *Hours & baskets*, *Calendar & seasons*, *Payments & voids*, *Omnichannel*.

**Data quality** (`src/quality/dq_checks.yml`, run by `platform_common.dq` with
[DQX](https://databrickslabs.github.io/dqx/) 0.17.0): rules per table with level `error` or
`warn`. Results per rule land in `<catalog>.ops.dq_results`, sample failing rows in
`ops.dq_failures`, and show on the Platform Ops *Data quality* page. Rules marked
`enforce: true` (critical error rules in silver and gold) stop the job when they fail; the
rest are report-only. The silver expectations in `tables.yml` still decide which rows are
dropped.

**Master data history (SCD Type 2)** lives in core: `gold.dim_product` and `gold.dim_store`
keep every version (`valid_from` / `valid_to` / `is_current`). Sales facts use the current
version. Price on a given day:

```sql
SELECT product_id, unit_price FROM prod.gold.dim_product
WHERE TIMESTAMP'2026-12-01' >= valid_from AND (valid_to IS NULL OR TIMESTAMP'2026-12-01' < valid_to);
```

KPI formulas: [../../docs/kpi-definitions.md](../../docs/kpi-definitions.md).

Run the tests with `pytest projects/sales` from the repo root.
