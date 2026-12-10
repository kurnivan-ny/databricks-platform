"""Post-deploy check of the governance bundle (run by ``scripts/bundle.sh governance <t> verify``).

Enforced target (PROD): both policies exist on the catalog, no gold cost or region column
is untagged, and the access table exists. Not enforced (DEV): none of the policies exist.
Uses the SQL warehouse, like the dashboard checks; prints PASS/FAIL lines, exits 1 on FAIL.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from platform_common.governance import (
    ACCESS_TABLE,
    FILTER_POLICY,
    MASK_POLICY,
    SEMANTIC_PRIVILEGES,
    SEMANTIC_SCHEMA,
    VIEWERS,
    Settings,
    untagged_columns_sql,
)
from platform_common.identifiers import qualified_name

Query = Callable[[str], list[list[Any]]]


def checks(settings: Settings, enforce: bool, query: Query) -> list[tuple[bool, str]]:
    policies = {
        row[0] for row in query(f"SHOW POLICIES ON CATALOG {qualified_name(settings.catalog)}")
    }
    ours = {MASK_POLICY, FILTER_POLICY}
    if not enforce:
        left = sorted(ours & policies)
        return [(not left, f"no ABAC policies on {settings.catalog} (found: {left or 'none'})")]
    results = [(ours <= policies, f"policies {sorted(ours)} on {settings.catalog}")]
    semantic = qualified_name(settings.catalog, SEMANTIC_SCHEMA)
    granted = {
        (str(r[0]).lower(), str(r[1]).upper()) for r in query(f"SHOW GRANTS ON SCHEMA {semantic}")
    }
    missing = [p for p in SEMANTIC_PRIVILEGES if (VIEWERS, p) not in granted]
    detail = f": missing {', '.join(missing)}" if missing else ""
    results.append((not missing, f"{VIEWERS} may read {semantic}{detail}"))
    for schema in settings.revoked_schemas:
        name = qualified_name(settings.catalog, schema)
        left = sorted(
            str(r[1]).upper()
            for r in query(f"SHOW GRANTS ON SCHEMA {name}")
            if str(r[0]).lower() == VIEWERS
        )
        results.append((not left, f"{VIEWERS} have no access to {name} (found: {left or 'none'})"))
    untagged = query(untagged_columns_sql(settings))
    names = ", ".join(f"{r[0]}.{r[1]}.{r[2]} ({r[3]})" for r in untagged)
    results.append(
        (not untagged, f"every cost/region column tagged{': ' + names if names else ''}")
    )
    try:
        users = query(
            f"SELECT count(DISTINCT lower(user_email)) FROM {settings.name(ACCESS_TABLE)}"
        )
        results.append((True, f"access table exists ({users[0][0]} user(s))"))
    except RuntimeError as exc:
        results.append((False, f"access table {settings.name(ACCESS_TABLE)}: {exc}"))
    return results


def main(argv: list[str] | None = None) -> int:
    from verify_dashboards import cli, query_rows, warehouse_by_name

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project-dir", required=True, type=Path)
    parser.add_argument("--target", required=True)
    args = parser.parse_args(argv)

    config = cli("bundle", "validate", "-t", args.target, cwd=args.project_dir)
    variables = config.get("variables", {})

    def value(name: str) -> str:
        return str(variables[name].get("value", variables[name].get("default", "")))

    settings = Settings(
        catalog=value("catalog"),
        schema=value("governance_schema"),
        viewer_schemas=tuple(s.strip() for s in value("viewer_schemas").split(",") if s.strip()),
        revoked_schemas=tuple(s.strip() for s in value("revoked_schemas").split(",") if s.strip()),
    )
    warehouse = warehouse_by_name()
    results = checks(
        settings, value("enforce_abac") == "true", lambda sql: query_rows(sql, warehouse)
    )
    for ok, message in results:
        print(f"[{'PASS' if ok else 'FAIL'}] governance: {message}")
    failures = sum(not ok for ok, _ in results)
    print(f"{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
