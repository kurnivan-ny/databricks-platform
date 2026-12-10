"""Python-defined resources of the core bundle: the daily job (shared factory).

Source (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate -> gold -> DQ +
metric views -> quality checks. CI runs it after every deploy. The tasks, environments and
parameters come from platform_common.bundle; only what differs per project is set here.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "core",
    description=(
        "Ingests the shared master data (stores, products) from Neon and builds the"
        " dimensions every domain joins: gold.dim_store, dim_product (SCD Type 2) and dim_date."
    ),
    # Before every domain job (sales starts at 06:00 UTC).
    cron="0 45 5 * * ?",
)
