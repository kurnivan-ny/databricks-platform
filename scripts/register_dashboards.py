"""Record the deployed dashboards of a bundle target in ``<catalog>.<ops>.dashboards``.

``system.access.audit`` logs dashboard views by id only; the Platform Usage & Governance
*Access & usage* page joins this table to show names. Run by
``scripts/bundle.sh <project> <t> deploy``.

Usage: python scripts/register_dashboards.py --project-dir projects/sales --target dev
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from verify_dashboards import cli, query_rows, warehouse_by_name

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "python"))

from platform_common.identifiers import qualified_name
from platform_common.ops_log import DASHBOARDS, TABLE_COMMENTS, TABLE_DDL, sql_literal


def statements(catalog: str, schema: str, project: str, dashboards: dict[str, Any]) -> list[str]:
    table = qualified_name(catalog, schema, DASHBOARDS)
    rows = [
        f"({sql_literal(r['id'])}, {sql_literal(r.get('display_name') or key)}, "
        f"{sql_literal(project)}, {sql_literal(key)})"
        for key, r in sorted(dashboards.items())
        if r.get("id")
    ]
    if not rows:
        return []
    return [
        f"CREATE TABLE IF NOT EXISTS {table} ({TABLE_DDL[DASHBOARDS]}) "
        f"COMMENT {sql_literal(TABLE_COMMENTS[DASHBOARDS])}",
        f"MERGE INTO {table} AS t USING (SELECT * FROM VALUES {', '.join(rows)} "
        "AS s(dashboard_id, display_name, project, resource_key)) AS s "
        "ON t.project = s.project AND t.resource_key = s.resource_key "
        "WHEN MATCHED THEN UPDATE SET dashboard_id = s.dashboard_id, "
        "display_name = s.display_name, updated_at = current_timestamp() "
        "WHEN NOT MATCHED THEN INSERT (dashboard_id, display_name, project, resource_key, "
        "updated_at) VALUES (s.dashboard_id, s.display_name, s.project, s.resource_key, "
        "current_timestamp())",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project-dir", required=True, type=Path)
    parser.add_argument("--target", required=True)
    args = parser.parse_args(argv)

    summary = cli("bundle", "summary", "-t", args.target, cwd=args.project_dir)
    dashboards = (summary.get("resources") or {}).get("dashboards") or {}
    if not dashboards:
        print("no dashboards in bundle; nothing to register")
        return 0
    variables = summary.get("variables") or {}

    def value(name: str, default: str) -> str:
        entry = variables.get(name) or {}
        return str(entry.get("value", entry.get("default", default)))

    catalog, schema = value("catalog", args.target), value("ops_schema", "ops")
    project = (summary.get("bundle") or {}).get("name") or args.project_dir.name
    warehouse = warehouse_by_name()
    for sql in statements(catalog, schema, project, dashboards):
        query_rows(sql, warehouse)
    print(f"registered {len(dashboards)} dashboard(s) in {catalog}.{schema}.{DASHBOARDS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
