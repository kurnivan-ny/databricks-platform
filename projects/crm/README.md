# crm project

Customers and loyalty: who the members are, what they buy, how their points and campaigns
perform, and how well customer service answers them. Built from the Neon `crm` schema and
the sales project's member receipts. Dashboard: **Customer & Loyalty**.

* **Bundle:** `crm`, targets `dev` (catalog `dev`, bronze = frozen copy of PROD) and
  `prod` (catalog `prod`, ingests from the source).
* **Job `crm_daily`**, run by `retail_daily` after `store_ops_daily` (it reads `sales` gold; own 07:00 schedule paused):
  `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
  `publish_metric_views` → `quality_checks`. Failures email the deploying user.
* **Data flow:** [diagram](../../docs/diagrams/crm-data-flow.svg).

## What it builds

| Layer | Tables |
|---|---|
| bronze | `crm_customers`, `crm_loyalty_ledger`, `crm_campaigns`, `crm_campaign_responses`, `crm_service_tickets`, `crm_nps_responses` (loads by `updated_at`; ledger and responses append by `created_at`) |
| silver | the same tables typed, deduped and checked (bad rows go to `ops.quarantine`); `crm_customers_history` (SCD2) |
| gold | `dim_customer` (SCD2, pseudonymous), `fct_crm_customer_month`, `fct_crm_store_month`, `fct_crm_campaign`, `fct_crm_campaign_month`, `fct_crm_service_month`, `fct_crm_nps_month`, `fct_crm_member_rfm_month` (RFM, cohort, re-activation, intervals, omnichannel, CLV margin) |
| semantic | metric views `crm_member_metrics`, `crm_store_metrics`, `crm_campaign_metrics`, `crm_campaign_detail_metrics`, `crm_service_metrics`, `crm_nps_metrics`, `crm_rfm_metrics` |

The project also adds one table to sales: `gold.fct_sales_member_txn` (one row per member
receipt), so crm reads sales **gold**, never sales silver.

## Personal data

Names, e-mails, phones and birth dates exist only in bronze (a raw copy that is never
granted to business users). Silver and gold carry `customer_id`, home store, tier and
dates. Region row filters use the member's home store region; points balances and campaign
costs are `confidential` (masked without cost access).

## KPIs

Members, new members, active members (bought in 12 months), repeat rate, monthly churn,
member sales share, member vs non-member ATV, points earned / redeemed / outstanding /
liability, points breakage, campaign response, return on spend, CAC, tickets, resolution time, SLA, CSAT, NPS, RFM segments, cohort retention, re-activation, days between purchases, omnichannel buyers and CLV.
Definitions: [KPI definitions](../../docs/kpi-definitions.md#crm-and-customer-service).

## Assumptions to confirm

* 1 loyalty point = 0.01 (USD) for the liability.
* SLA = ticket resolved within 48 hours; CSAT target 90 % (catalog placeholder).
* Tier history is derived from the points of the previous 12 months (SILVER 1250, GOLD 2900),
  because the source keeps only today's tier.
* `dim_customer` is built here, not in core (core's job reads only the `mdm` schema).

## Config and tests

`src/ingestion/sources.yml`, `src/tables/tables.yml` (+ SQL), `src/quality/dq_checks.yml`,
`src/metric_views/`, `dashboards/crm_overview.spec.yml`. Tests:
`pytest shared/tests/test_projects.py projects/crm`. Verify in DEV:
`bash scripts/bundle.sh crm dev validate`, then deploy and run the job (see the runbook).
