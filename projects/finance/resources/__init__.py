"""Python-defined resources of the finance bundle: the daily job (shared factory).

Neon finance schema (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate
-> gold P&L -> DQ + metric views -> reconciliation. Runs after core, sales_daily (revenue
and COGS come from the sales fact gold.fct_sales_store_month) and store_ops_daily (staff cost
comes from gold.fct_store_ops_labour_location_day). CI runs it after every deploy.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "finance",
    description=(
        "Ingests the Neon finance schema (store expenses, sales budget) into bronze, builds"
        " the store P&L per month in gold with the sales project's revenue and COGS,"
        " publishes the finance metric view and reconciles revenue and expenses."
    ),
    cron="0 45 6 * * ?",
)
