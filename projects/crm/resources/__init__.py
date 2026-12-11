"""Python-defined resources of the crm bundle: the daily job (shared factory).

Neon crm schema (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate ->
gold member, store, campaign and service facts -> DQ + metric views -> reconciliation. Runs
after core and sales_daily (member receipts come from the sales fact
gold.fct_sales_member_txn). CI runs it after every deploy.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "crm",
    description=(
        "Ingests the Neon crm schema (members, loyalty ledger, campaigns, service tickets)"
        " into bronze, builds the member, member-sales, campaign and customer service facts"
        " in gold from them and the sales project's member receipts, publishes the CRM"
        " metric views and reconciles member sales, points balances and tickets."
    ),
    cron="0 0 7 * * ?",
    quality_checks=True,
)
