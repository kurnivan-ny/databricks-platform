"""Python-defined resources of the inventory bundle: the daily job (shared factory).

Neon inventory schema (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate
-> gold -> DQ + metric views -> reconciliation. Runs after core and sales_daily (it reads
the shared dimensions gold.dim_store and gold.dim_product). CI runs it after every deploy.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "inventory",
    description=(
        "Ingests the Neon inventory schema (stock movements, stock on hand) into bronze,"
        " builds silver and the daily stock table in gold, publishes the inventory metric"
        " view and reconciles the gold closing stock with the source."
    ),
    cron="0 30 6 * * ?",
)
