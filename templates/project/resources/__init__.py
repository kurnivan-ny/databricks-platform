"""Python-defined resources of the __PROJECT__ bundle: the daily job (shared factory).

Source (JDBC; DEV: frozen copy of PROD bronze) -> bronze -> silver -> DQ gate -> gold -> DQ +
metric views -> quality checks. CI runs it after every deploy. The tasks, environments and
parameters come from platform_common.bundle; only what differs per project is set here.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "python"))

from platform_common.bundle import daily_job_resources

load_resources = daily_job_resources(
    "__PROJECT__",
    description="TODO(new-project): what this job produces, in one or two sentences.",
    # TODO(new-project): schedule it after the projects whose tables this one reads.
    cron="0 0 6 * * ?",
    # True once src/jobs/entrypoint.py has a `quality-checks` command in EXTRA.
    quality_checks=False,
)
