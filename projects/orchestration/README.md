# orchestration project

The daily PROD batch as **one job**, `retail_daily` (05:45 UTC): it runs every project's own
job with `run_job_task`, in dependency order, instead of separate cron schedules a few minutes
apart. The project jobs keep their definitions; their own schedules are **PAUSED** (do not
unpause them: the job would run twice). `forecasting_weekly` and `platform_ops_retention` keep
their own weekly schedules. In DEV the job is not scheduled.

![Job flow](../../docs/diagrams/orchestration-flow.svg)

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
| `retail_overview` | finance, crm | every domain |
| `governance` | retail_overview | runs after any outcome (`run_if: ALL_DONE`) |

`tests/test_orchestration.py` checks the graph and that every cross-project read in a
project's `src/` is upstream of it.

## How it is built

* A bundle cannot reference another bundle's job, so each job id is **looked up by name** at
  deploy time (`variables.<project>_job.lookup.job`; DEV looks up `[dev] <project>_daily`).
  `changed_projects.py` deploys this project last. Redeploy it when a project job is deleted
  and recreated (new id). Deploying it needs every project job to exist in that workspace
  (including `retail_overview_daily`).
* `full_refresh` (default `false`) is a job parameter passed to the jobs that ingest.
* At most two project jobs run at once; Free Edition allows five concurrent tasks per account.
* Failures email the deploying user in PROD.
* CI deploys it but does not run it (`scripts/bundle.sh orchestration <t> run` finds no
  `orchestration_daily` job and skips).

Run, repair and backfill: [runbook](../../docs/runbook.md#daily-prod-batch-orchestration).
