# scm project

**Do suppliers deliver, and do stores and online customers get their goods on time?** Inbound (supplier to
DC), outbound and transport (DC to store), online fulfilment, DC labour, capacity and cycle time, from the
Neon `scm` schema. Dashboard: **Supply Chain**.

![SCM data flow](../../docs/diagrams/scm-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh scm dev deploy
bash scripts/bundle.sh scm dev run      # scm_daily
bash scripts/bundle.sh scm dev verify
.venv/Scripts/python -m pytest projects/scm
```

Needs `core` and `inventory` first (`dim_*`, `fct_inventory_dc_stock_day`) and `sales` (online units for the cost estimate).

## Sources (Neon `scm` into bronze `scm_*`)

| Tables | Load |
|---|---|
| `purchase_orders`, `po_lines`, `store_orders`, `delivery_orders`, `do_lines`, `fulfillment_orders`, `sla`, `targets`, `dc_capacity`, `truck_trips`, `truck_trip_stops` | update by `updated_at`, merged on the key |
| `inbound_events`, `outbound_events`, `store_feedback`, `manpower_shifts` | append by `created_at` |

Master data is owned by core; DC stock is built by inventory and published for scm by `scm_dc_stock_metrics`.

## Gold tables

| Table | Grain |
|---|---|
| `fct_scm_inbound_day` | DC, supplier, product, PO day |
| `fct_scm_outbound_day` | DC, store, transporter, order day |
| `fct_scm_fulfillment_day` | location, type, order day (online) |
| `fct_scm_productivity_day` | DC, area, brand, day (DC labour) |
| `fct_scm_journey_step_day` | process, step, DC, day (hours since the previous step, SLA) |
| `fct_scm_order_cycle` | one row per PO and DO: milestone and cycle hours |
| `fct_scm_dc_capacity_day`, `fct_scm_truck_trip_day` | DC capacity use; truck trips by transporter and vehicle type |
| `fct_scm_replenishment_week` | store, category, week: units shipped (read by forecasting) |
| `fct_scm_online_cost_month` | DC, month: estimated pick and pack cost |

Facts are at **day** grain (zero-filled) so last year can be compared; the order grain stays in silver.

## Metric views (`semantic`)

`scm_inbound_metrics`, `scm_outbound_metrics`, `scm_fulfillment_metrics`, `scm_productivity_metrics`,
`scm_journey_metrics`, `scm_dc_stock_metrics`, `scm_cycle_time_metrics`, `scm_dc_capacity_metrics`,
`scm_truck_metrics`, `scm_replenishment_metrics`, `scm_online_cost_metrics`. Formulas:
[KPI definitions](../../docs/kpi-definitions.md#supply-chain-kpis-scm-project).

## Dashboard *Supply Chain*

| Page | Shows |
|---|---|
| Overview | fill rate, store OTIF, supplier OTIF, delivery on time, online fulfilment time, output per hour; OTIF heatmap, DC scorecard |
| Inbound | received units, lead time, on time, supplier OTIF, shortage rate, dock-to-stock; supplier scorecard, journey |
| Outbound & transport | shipped units, fill rate, outbound lead time, store OTIF, transit time; transporter scorecard |
| DC stock & productivity | DC stock and value, days of cover, stockout rate, productivity vs target |
| Transport & capacity | truck fill, trips under 60 % full, DC capacity use, online pick and pack cost per order |
| Cycle time | end-to-end, inbound and outbound cycle with P90 and stages |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month, region, DC, month status.

## How it runs

Job `scm_daily`, run by `retail_daily` after `inventory`: `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` + `publish_metric_views` → `quality_checks`.

**Checks that stop the job:** every gold fact is not empty and adds up to silver (delivery orders and shipped units, PO lines and ordered units, online orders, labour units and cost, step events).

## Design notes

* Online orders have no order time in the source: it is `promised_at` minus 24 hours. Inbound "on time" is the supplier's promised date (`expected_at`); `scm.targets` has no inbound targets.
* **Cycle time** counts completed orders only. A PO and the delivery orders it feeds are not linked, so end to end = inbound average + outbound average and its P90 is the sum of the two (an upper bound).
* **DC capacity use** = units handled (received + shipped, online from the DC included) vs `scm.dc_capacity`, on days with labour rows.
* **Truck fill** = loaded units / capacity units; m3 is computed from volumes.
* **Online cost per order is an estimate**: DC-fulfilled orders x units per order x the DC's outbound labour cost per unit. Picking and packing only; no courier or last-mile cost.
* Forecasting runs after scm because it reads `fct_scm_replenishment_week`.

## Access (PROD)

`region` (outbound and store-fulfilled online facts) limits rows. Purchase orders, DC stock and DC labour have **no region** (a DC serves several regions): network level; a region-restricted user sees outbound cycle time but not inbound, and no DC-fulfilled online orders. `transport_cost`, `manpower_cost`, DC `stock_value`, `outbound_labour_cost` and `est_pick_pack_cost` (and `*_py`) are **confidential**. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
