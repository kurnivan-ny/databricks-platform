"""Python-defined resources of the sales bundle: the daily job (shared factory).

Neon POS (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate -> gold
-> DQ + metric views -> quality checks. CI runs it after every deploy.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "sales",
    description=(
        "Ingests the Neon POS database into bronze over JDBC (watermarks and run log in the"
        " ops schema), builds silver/gold Delta tables from the SQL table registry,"
        " publishes the KPI metric views and runs quality checks."
    ),
    cron="0 0 6 * * ?",
)
