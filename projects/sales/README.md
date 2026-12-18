# sales project

**How much do we sell, in stores and online, and which stores convert visitors?** Sales and store
performance from the Neon `pos` schema (receipts, lines, traffic, web sessions, gift cards). Dashboard:
**Sales & Store Performance**; Genie space: **Sales Assistant**.

## Quick start

```bash
bash scripts/bundle.sh sales dev deploy   # job, metric views, dashboard, Genie space
bash scripts/bundle.sh sales dev run      # run sales_daily once
bash scripts/bundle.sh sales dev verify   # every dashboard query
.venv/Scripts/python -m pytest projects/sales
```

Needs `core` first (`gold.dim_store`, `gold.dim_product`, `gold.dim_date`).

## Sources (Neon `pos` into bronze `sales_pos_*`)

| Table | Load |
|---|---|
| `transactions`, `transaction_lines` | append by `created_at`, insert-only on keys |
| `store_traffic`, `gift_cards` | update by `updated_at`, merged on keys |
| `voids`, `web_sessions_day`, `online_order_cancellations`, `gift_card_ledger` | append by `created_at` |

Silver: `sales_transaction_lines`, `sales_store_traffic` and the five newer sources (merge on keys; rejects go to `ops.quarantine`).

## Gold tables

| Table | Grain |
|---|---|
| `fct_sales_store_day` | store, day, channel (`STORE` / `ONLINE`) |
| `fct_sales_product_day` | store, product, day, channel; rows only where something sold. Source for inventory and merchandising |
| `fct_sales_store_month`, `fct_sales_category_month` | store (and category), month; `STORE` channel only; hold the like-for-like last year (`*_py`, same days) and the comparable-store flag, which a daily fact cannot express in a metric view |
| `fct_sales_channel_month` | store, month, channel: store and online side by side, with click and collect |
| `fct_sales_member_txn` | one row per member receipt (read by crm) |
| `fct_sales_store_hour` | store, day, hour (physical stores; also used by store_ops) |
| `fct_sales_basket_month`, `fct_sales_basket_category_month`, `fct_sales_basket_pair_month` | baskets per month (all 15 category pairs per region) |
| `fct_sales_payment_day` | payment method per store and day |
| `fct_sales_void_day`, `fct_sales_void_cashier_day` | till voids per store, and per employee (outlier ranking) |
| `fct_sales_web_day` | web sessions and orders (no store, no region) |
| `fct_sales_online_day`, `fct_sales_o2o_day` | online orders; online-to-offline (BORIS, uncollected click and collect, endless aisle) |
| `fct_sales_giftcard_day` | gift card issue, redeem, expire, balance |
| `fct_sales_calendar_day` | net sales with Lebaran-aligned and same-weekday last year |

## Metric views (`semantic`)

`sales_store_metrics`, `sales_category_metrics`, `sales_channel_metrics`, `sales_hourly_metrics`,
`sales_basket_metrics`, `sales_basket_category_metrics`, `sales_basket_pair_metrics`, `sales_payment_metrics`,
`sales_void_metrics`, `sales_void_cashier_metrics`, `sales_web_metrics`, `sales_online_order_metrics`,
`sales_o2o_metrics`, `sales_giftcard_metrics`, `sales_calendar_metrics`. Formulas: [KPI definitions](../../docs/kpi-definitions.md).

## Dashboard *Sales & Store Performance*

| Page | Shows |
|---|---|
| Sales | KPI cards, net sales and SSSG trends, net sales by region, growth heatmap, movers, category mix, store scorecard |
| Store performance | traffic and conversion trends, footfall vs conversion, store rankings, scorecard |
| Online | online net sales and share, orders, AOV, click and collect, online returns |
| Hours & baskets | sales per hour, peak hour, items per basket, category penetration, attach rate |
| Calendar & seasons | Lebaran-aligned and same-weekday year-on-year |
| Payments & voids | payment mix, void rate, gift card sales and breakage |
| Omnichannel | web conversion, cancellations, BORIS, uncollected, endless aisle |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month (last 3 complete months), region, store, store type. Design rules: [dashboard guide](../../docs/dashboards.md).
Diagram: [loss prevention and online flow](../../docs/diagrams/loss-and-online-flow.svg).

**Genie space `Sales Assistant`** (`genie/sales_assistant.geniespace.json`): ask the sales metric views
questions in plain language. Queries run as the person asking, so ABAC applies. Everyone has `CAN_RUN`.

## How it runs

Job `sales_daily`, run by `retail_daily` after `core` ([orchestration](../orchestration/README.md)):
`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` + `publish_metric_views` → `quality_checks`. DEV bronze is a frozen copy of PROD bronze.

**Checks:** metric views equal the Python reference (`src/sales/kpis.py`); hourly = store-day totals; payment mix = net sales; gift card ledger = balance; cancelled orders never in sales; online-to-offline counts = silver (`src/sales/checks.py`). DQX rules: `src/quality/dq_checks.yml`; enforced silver rules stop the job before gold ([runbook](../../docs/runbook.md#data-quality-dqx)).

## Design notes

* **Channels.** Receipts carry `channel`; an online order without a fulfilling store books to the virtual store `S900 Online` (no region, so a region-restricted user does not see it). Store KPIs (sales per m2, conversion, ATV, SSSG) read the `STORE` channel only.
* **Gift cards** sold are a liability, never net sales; `GIFT_CARD` is a payment method (a redemption).
* **Voids** are not tied to a cashier's receipts, so employees are ranked by their voids against the store average.
* **Master data history** (SCD2) lives in [core](../core/README.md); facts use the current version.

## Access (PROD)

`region` carries the row scope; `cogs` and everything derived from it (gross margin) is **confidential**. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
