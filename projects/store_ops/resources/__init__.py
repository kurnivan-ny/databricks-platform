"""Python-defined resources of the store_ops bundle: the daily job (shared factory).

Neon hr schema (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate -> gold
-> DQ + metric views -> reconciliation. Runs after core and sales (it reads the shared
dimensions and the sales fact fct_sales_store_day) and BEFORE finance, which takes its staff
cost from fct_store_ops_labour_location_day. CI runs it after every deploy.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "store_ops",
    description=(
        "Ingests the Neon hr schema (employees, shifts, trainings, audits, safety incidents) and"
        " pos.cash_counts into bronze, builds silver"
        " (no personal data) and the gold store labour facts (shifts, labour cost, staffing"
        " against traffic and sales, headcount and turnover, staffing by hour, audits, safety and"
        " cash control), publishes the store operations"
        " metric views and reconciles every fact with silver."
    ),
    cron="0 20 6 * * ?",
)
