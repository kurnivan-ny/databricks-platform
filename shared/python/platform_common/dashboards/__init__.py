"""Business dashboards generated from YAML specs in the Sales & Store Performance design.

    projects/<p>/dashboards/<name>.spec.yml  --build_dashboards.py-->  <name>.lvdash.json

Modules: `theme` (colours, formats, uiSettings), `widgets` (KPI cards, charts, tables),
`filters` (the global filter panel), `sql` (query lines, parameters, text macros),
`status` (freshness datasets read from `semantic.data_status`) and `spec` (YAML -> dashboard JSON).
"""

from platform_common.dashboards.spec import build, build_file, load
from platform_common.dashboards.status import data_status_datasets

__all__ = ["build", "build_file", "data_status_datasets", "load"]
