# orchestration project

**The daily PROD batch as one job.** `retail_daily` (05:45 UTC) starts every project job with a
`run_job_task`, in dependency order, so a project never starts before the gold tables it reads are fresh.
Dashboard: none.

![Job flow](../../docs/diagrams/orchestration-flow.svg)

## What runs when

| Job | Schedule | Notes |
|---|---|---|
| `retail_daily` | daily 05:45 UTC (PROD) | in DEV it is not scheduled |
| project jobs (`<project>_daily`) | own cron, **paused** | do not unpause: the project would run twice |
| `forecasting_weekly` | Mondays 08:00 UTC | not part of `retail_daily` |
| `platform_ops_retention` | Sundays 03:00 UTC | not part of `retail_daily` |

## Task order

| Task | Waits for | Reads from (gold) |
|---|---|---|
| `core` | - | - |
| `sales` | core | dimensions |
| `store_ops` | sales | sales |
| `inventory` | sales | sales |
| `crm` | store_ops | sales (waits for `store_ops` only to keep two lanes) |
| `scm` | inventory | sales, inventory |
| `merchandising` | scm | sales, inventory, scm |
| `finance` | merchandising, store_ops | sales, inventory, scm, merchandising, store_ops |
| `retail_overview` | finance, crm | every domain (forecasting gold is the latest weekly run) |
| `governance` | retail_overview | runs after any outcome (`run_if: ALL_DONE`) to re-assert the policies |

`tests/test_orchestration.py` checks the graph and that every cross-project read in a project's `src/` is upstream of it.

## How it is built

* A bundle cannot reference another bundle's job, so each job id is **looked up by name** at deploy time (DEV looks up `[dev] <project>_daily`). `scripts/changed_projects.py` deploys this project last; redeploy it when a project job is deleted and recreated. Deploying it needs every project job to exist in that workspace.
* Parameter `full_refresh` (default `false`) goes to the jobs that ingest.
* At most two project jobs run at once; Free Edition allows five concurrent tasks per account. Failures email the deploying user in PROD.
* The simulator skips scheduled ticks 05-08 UTC so it does not write during the batch; the Platform Ops alerts run at 08:30 UTC, after it.
* CI deploys it but does not run it (`bundle.sh orchestration <target> run` finds no `orchestration_daily` and skips).

Run, repair and backfill: [runbook](../../docs/runbook.md#daily-prod-batch-orchestration).
