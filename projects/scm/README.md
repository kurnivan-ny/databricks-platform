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
| bronze | `scm_purchase_orders`, `scm_po_lines`, `scm_store_orders`, `scm_delivery_orders`, `scm_do_lines`, `scm_fulfillment_orders`, `scm_sla`, `scm_targets` | update by `updated_at`, merged on the key |
| bronze | `scm_inbound_events`, `scm_outbound_events`, `scm_store_feedback`, `scm_manpower_shifts` | append by `created_at` (insert-only) |
| silver | same 12 names | merge on keys; rows that break a rule go to `<table>_quarantine` |
| gold | `fct_scm_outbound_day`, `fct_scm_inbound_day`, `fct_scm_fulfillment_day`, `fct_scm_productivity_day` | replace; one row per key and **day** (zero-filled), additive measures, last year (`*_py`) |
| gold | `fct_scm_journey_step_day` | replace; step events with hours since the previous step and the SLA |
| semantic | `scm_outbound_metrics`, `scm_inbound_metrics`, `scm_fulfillment_metrics`, `scm_productivity_metrics`, `scm_journey_metrics`, `scm_dc_stock_metrics` | all KPI formulas |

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
* `transport_cost`, `manpower_cost` and DC `stock_value` (each with `_py`) are
  **confidential**: empty without cost access.

How to grant: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).

## Assumptions to know

* Online orders have no order time in the source: it is `promised_at` minus 24 hours.
* "On time" for inbound is the date the supplier promised (`expected_at`); there is no
  pre-putaway event, so lead time ends at goods receipt.
* `scm.targets` has no inbound targets, so inbound KPIs have no per-month target.
