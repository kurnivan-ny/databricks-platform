# crm project

**Who are our members, what do they buy, and how do loyalty, campaigns and customer service perform?**
Built from the Neon `crm` schema and the sales member receipts. Dashboard: **Customer & Loyalty**.

![CRM data flow](../../docs/diagrams/crm-data-flow.svg)

## Quick start

```bash
bash scripts/bundle.sh crm dev deploy
bash scripts/bundle.sh crm dev run      # crm_daily
bash scripts/bundle.sh crm dev verify
.venv/Scripts/python -m pytest shared/tests/test_projects.py projects/crm
```

Needs `core` and `sales` first (it reads sales **gold**, never silver).

## Sources (Neon `crm` into bronze `crm_*`)

| Table | Load |
|---|---|
| `customers`, `campaigns`, `service_tickets`, `vouchers` | update by `updated_at` |
| `loyalty_ledger`, `campaign_responses`, `nps_responses`, `voucher_redemptions` | append by `created_at` |

Silver: the same tables typed and deduped (bad rows to `ops.quarantine`) plus `crm_customers_history` (SCD2).

## Gold tables

| Table | Grain |
|---|---|
| `dim_customer` | SCD2, pseudonymous (built here, not in core: core's job reads only `mdm`) |
| `fct_crm_customer_month` | customer, month: sales, visits, points |
| `fct_crm_store_month` | store, month: member vs total sales |
| `fct_crm_campaign`, `fct_crm_campaign_month` | campaign results (when the 7-day window closes) |
| `fct_crm_service_month` | store, month, channel, reason: tickets, resolution, CSAT |
| `fct_crm_nps_month` | store, channel, month: NPS |
| `fct_crm_member_rfm_month` | member, month: RFM, cohort, re-activation, purchase intervals, omnichannel, CLV margin |
| `fct_crm_voucher_month` | month issued, store, campaign, redemption channel: O2O vouchers issued, redeemed, expired, cross-channel, discount cost, basket uplift (forward-only) |

Sales adds `fct_sales_member_txn` (one row per member receipt) for this project.

## Metric views (`semantic`)

`crm_member_metrics`, `crm_store_metrics`, `crm_campaign_metrics`, `crm_campaign_detail_metrics`,
`crm_service_metrics`, `crm_nps_metrics`, `crm_rfm_metrics`, `crm_voucher_metrics`. Formulas:
[KPI definitions](../../docs/kpi-definitions.md#crm-and-customer-service).

## Dashboard *Customer & Loyalty*

| Page | Shows |
|---|---|
| Overview | members, new members, member sales share, member net sales and ATV, CSAT |
| Members & loyalty | active members, repeat rate, churn, points earned, redeemed, liability |
| Campaigns | members contacted, response and open rate, attributed net sales, campaign cost, return on spend |
| Customer service | tickets opened and resolved, resolution time, resolved within SLA, CSAT |
| RFM & retention | RFM segments, champions, cohort retention, re-activation, days between purchases, omnichannel buyers |
| Loyalty & NPS | NPS, detractors, points breakage, member penetration, cost per new buyer |
| O2O vouchers | vouchers issued and redeemed, redemption rate, cross-channel share (online to store, store to online), discount given, basket uplift |
| About | freshness, how to read, KPI formulas, lineage, owner |

Filters: month, region, store, month status, tier (member pages).

## How it runs

Job `crm_daily`, run by `retail_daily` after `store_ops`: `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` + `publish_metric_views` → `quality_checks`.

## Design notes

* **Personal data** (names, e-mails, phones, birth dates) exists only in bronze, which business users cannot read. Silver and gold carry `customer_id`, home store, tier and dates.
* 1 loyalty point = 0.01 USD for the liability. SLA = resolved within 48 hours (placeholder); CSAT target 90 % (placeholder).
* Tier history is rebuilt from the points of the previous 12 months (SILVER from 1,250, GOLD from 2,900) because the source keeps only today's tier.
* Return on spend and CAC are attributed, **not incremental** (no holdout group).

## Access (PROD)

`region` uses the member's home store region. Points balances and campaign costs (and CLV, which uses margin) are **confidential**. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
