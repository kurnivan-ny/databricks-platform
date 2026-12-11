"""Python-defined resources of the merchandising bundle: the daily job (shared factory).

Neon merch schema (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate
-> gold promotion, price and assortment facts -> DQ + metric views -> reconciliation. Runs
after core, sales_daily and inventory_daily (it reads sales receipt lines, the inventory
stock fact and the shared dimensions). CI runs it after every deploy.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "merchandising",
    description=(
        "Ingests the Neon merch schema (price history, promotions, promotion items,"
        " assortment) into bronze, builds silver and the promotion, price and assortment"
        " facts in gold, publishes the merchandising metric view and reconciles promotion"
        " sales with the sales receipt lines."
    ),
    cron="0 50 6 * * ?",
)
