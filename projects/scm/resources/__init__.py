"""Python-defined resources of the scm bundle: the daily job (shared factory).

Neon scm schema (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate -> gold
-> DQ + metric views -> reconciliation. Runs after core and inventory (it reads the shared
dimensions and inventory's DC stock fact). CI runs it after every deploy.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "scm",
    description=(
        "Ingests the Neon scm schema (purchase orders, delivery orders, step events, online"
        " fulfilment, DC labour) into bronze, builds silver and the gold supply-chain facts,"
        " publishes the SCM metric views and reconciles every fact with silver."
    ),
    cron="0 40 6 * * ?",
)
