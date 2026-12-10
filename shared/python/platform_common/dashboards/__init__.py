"""Business dashboards generated from YAML specs in the Sales & Store Performance design.

    projects/<p>/dashboards/<name>.spec.yml  --build_dashboards.py-->  <name>.lvdash.json

Modules: `theme` (colours, formats, uiSettings), `widgets` (KPI cards, charts, tables),
`filters` (the global filter panel), `sql` (query lines, parameters, text macros) and
`spec` (YAML -> dashboard JSON).
"""

from platform_common.dashboards.spec import build, build_file, load

__all__ = ["build", "build_file", "load"]
