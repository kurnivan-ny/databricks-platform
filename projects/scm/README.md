# scm project

**Do suppliers deliver, and do stores and online customers get their goods on time?** Supply
chain KPIs for inbound (supplier to DC), outbound and transport (DC to store), online
fulfilment, DC labour and DC stock, from the Neon `scm` schema.

![SCM data flow](../../docs/diagrams/scm-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh scm dev validate       # read-only check
bash scripts/bundle.sh scm dev deploy         # job, 6 metric views, dashboard
bash scripts/bundle.sh scm dev run            # run scm_daily once
bash scripts/bundle.sh scm dev verify         # every dashboard query + governance
.venv/Scripts/python -m pytest projects/scm
```

Run `core` and `inventory` first: scm reads core's dimensions (`dim_store`, `dim_dc`,
`dim_supplier`, `dim_brand`, `dim_transporter`, `dim_product`) and inventory's
`fct_inventory_dc_stock_day`.

## What runs

**Job `scm_daily`**: 06:40 UTC (after `core`, `sales_daily` and `inventory`; paused in DEV).
Failures email the deploying user.

`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Layer | Tables | How they are written |
|---|---|---|
| bronze | `scm_purchase_orders`, `scm_po_lines`, `scm_store_orders`, `scm_delivery_orders`, `scm_do_lines`, `scm_fulfillment_orders`, `scm_sla`, `scm_targets`, `scm_dc_capacity`, `scm_truck_trips`, `scm_truck_trip_stops` | update by `updated_at`, merged on the key |
| bronze | `scm_inbound_events`, `scm_outbound_events`, `scm_store_feedback`, `scm_manpower_shifts` | append by `created_at` (insert-only) |
| silver | same 15 names | merge on keys; rows that break a rule go to `<table>_quarantine` |
| gold | `fct_scm_outbound_day`, `fct_scm_inbound_day`, `fct_scm_fulfillment_day`, `fct_scm_productivity_day` | replace; one row per key and **day** (zero-filled), additive measures, last year (`*_py`) |
| gold | `fct_scm_journey_step_day` | replace; step events with hours since the previous step and the SLA |
| gold (13.6) | `fct_scm_order_cycle` (one row per PO and DO), `fct_scm_dc_capacity_day`, `fct_scm_truck_trip_day`, `fct_scm_replenishment_week`, `fct_scm_online_cost_month` | replace; no last year |
| semantic | `scm_outbound_metrics`, `scm_inbound_metrics`, `scm_fulfillment_metrics`, `scm_productivity_metrics`, `scm_journey_metrics`, `scm_dc_stock_metrics`, `scm_cycle_time_metrics`, `scm_dc_capacity_metrics`, `scm_truck_metrics`, `scm_replenishment_metrics`, `scm_online_cost_metrics` | all KPI formulas |

Master data is not ingested here: core owns `mdm` (DCs, suppliers, brands, transporters).
DC stock is built by the inventory project (it owns the stock movements); the metric view
`scm_dc_stock_metrics` publishes it for SCM.

**Check that stops the job (`quality_checks`):** every gold fact is not empty and adds up to
silver (delivery orders and shipped units, PO lines and ordered units, online orders, labour
units and cost, step events).

## Dashboard *Supply Chain*

Same design as *Sales & Store Performance* ([dashboard guide](../../docs/dashboards.md)).

| Page | Shows |
|---|---|
| Overview | fill rate, store OTIF, supplier OTIF, delivery on time, online fulfilment time, output per hour vs last year; trends, OTIF heatmap, DC scorecard |
| Inbound | received units, lead time, on time, supplier OTIF, shortage rate, dock-to-stock; supplier scorecard and step-by-step journey |
| Outbound & transport | shipped units, fill rate, outbound lead time, delivery on time, store OTIF, transit time; transporter scorecard, outbound journey, online fulfilment and promise |
| DC stock & productivity | DC stock and value, units issued, days of cover, stockout rate, productivity vs target; DC scorecard |
| Transport & capacity | truck fill rate (units, m3), trips under 60 % full, DC capacity use, days over 90 % of capacity; fill by vehicle type and transporter, online pick and pack cost per order; truck and capacity scorecards |
| Cycle time | end-to-end, inbound and outbound cycle time and the supplier, DC processing and transit stages, each with its P90; cycle time by DC and store |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month (last 3 complete months), region, DC, month status (*Closed month*).

## KPIs

Definitions: [KPI definitions](../../docs/kpi-definitions.md#supply-chain-kpis-scm-project) and
[KPI catalog](../../docs/kpi-catalog.md). Every ratio is a ratio of sums over closed items
(received PO lines, issued or received delivery orders); open items show up in aging.

## Access (PROD)

* `region` (on outbound and online-fulfilment facts) limits rows to your regions. Purchase
  orders, DC stock and DC labour have **no region**: a DC serves several regions, so they
  are network-level. Online orders fulfilled from a DC have no region either, so a
  region-restricted user does not see them.
* `transport_cost`, `manpower_cost` and DC `stock_value` (each with `_py`), and the online
  labour cost columns (`outbound_labour_cost`, `est_pick_pack_cost`) are **confidential**:
  empty without cost access.
* `fct_scm_order_cycle` has a region on outbound rows only (the store's region); purchase
  orders have none, so a region-restricted user sees outbound cycle time but not inbound.

How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).

## Assumptions to know

* Online orders have no order time in the source: it is `promised_at` minus 24 hours.
* "On time" for inbound is the date the supplier promised (`expected_at`); there is no
  pre-putaway event, so lead time ends at goods receipt.
* `scm.targets` has no inbound targets, so inbound KPIs have no per-month target.
* **Cycle time (13.6):** completed orders only (an open order has no cycle yet). A PO and the
  delivery orders it later feeds are not linked, so end-to-end time = inbound average +
  outbound average; its P90 is the sum of the two P90 (an upper bound).
* **DC capacity use:** units handled = DC labour units (received + shipped, online orders from
  the DC included) against `scm.dc_capacity` of the month, on days with labour rows.
* **Truck fill:** `fill_rate` = loaded units ÷ capacity units (source contract); m3 is
  computed from the loaded and capacity volume. Trips come from the simulator's goods issue
  day, DC and transporter.
* **Online cost per order is an estimate:** no cost per online order exists. It is DC-fulfilled
  online orders × units per online order (units ÷ receipts of the virtual online store, from
  sales' `fct_sales_store_day`) × the DC's outbound labour cost per unit. Picking and packing
  only: no courier, packaging or last-mile cost. Store-fulfilled orders are not included.
* **Replenishment vs forecast:** the forecast is per store, channel and category, so the
  comparison is at store, category and week level (not product). `fct_scm_replenishment_week`
  (units shipped for `REPLENISH` store orders, by goods-issue week) is read by the forecasting
  job, which adds it to its accuracy table. Forecasting therefore runs after scm.
* **DEV:** the three new sources are not in PROD bronze until the first PROD run; the DEV
  ingestion reads them from Neon (incrementally) until then.
