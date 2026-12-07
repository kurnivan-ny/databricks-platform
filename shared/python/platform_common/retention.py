"""Retention for the ops tables: delete rows older than a configured number of days.

Configured per table in a small YAML file (``projects/platform_ops/src/retention.yml``)::

    schema_key: ops_schema
    tables:
      dq_failures: {column: checked_at, days: 30}

Only DELETEs are run. Predictive Optimization (enabled on the catalogs) compacts the files
and VACUUMs the deleted ones, so no OPTIMIZE / VACUUM is needed here. A table that does
not exist yet is skipped.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from platform_common.identifiers import qualified_name, validate_identifier

MIN_DAYS = 7  # guard against a typo deleting recent operational history


@dataclass(frozen=True)
class Rule:
    table: str
    column: str
    days: int


def parse_rules(data: Mapping[str, Any]) -> list[Rule]:
    rules = []
    for table, spec in (data.get("tables") or {}).items():
        unknown = set(spec) - {"column", "days"}
        if unknown:
            raise ValueError(f"{table}: unknown keys {sorted(unknown)}")
        rule = Rule(
            validate_identifier(table), validate_identifier(spec["column"]), int(spec["days"])
        )
        if rule.days < MIN_DAYS:
            raise ValueError(f"{table}: keep at least {MIN_DAYS} days (got {rule.days})")
        rules.append(rule)
    if not rules:
        raise ValueError("no retention rules")
    return rules


def load_rules(path: str | Path) -> list[Rule]:
    import yaml

    with Path(path).open(encoding="utf-8") as handle:
        return parse_rules(yaml.safe_load(handle) or {})


def delete_sql(catalog: str, schema: str, rule: Rule) -> str:
    return (
        f"DELETE FROM {qualified_name(catalog, schema, rule.table)} "
        f"WHERE {qualified_name(rule.column)} < current_timestamp() - INTERVAL {rule.days} DAYS"
    )


def apply(
    spark: Any,
    catalog: str,
    schema: str,
    rules: list[Rule],
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Run the deletes; returns rows deleted per table (tables that do not exist: skipped)."""
    deleted: dict[str, int] = {}
    for rule in rules:
        if not spark.catalog.tableExists(f"{catalog}.{schema}.{rule.table}"):
            log(f"{catalog}.{schema}.{rule.table}: not found, skipped")
            continue
        rows = spark.sql(delete_sql(catalog, schema, rule)).collect()
        count = int(rows[0][0]) if rows and rows[0][0] is not None else 0
        deleted[rule.table] = count
        log(f"{catalog}.{schema}.{rule.table}: {count} row(s) older than {rule.days} days deleted")
    return deleted
