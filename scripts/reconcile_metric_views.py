"""Prove that a new metric view returns the same numbers as the one it replaces.

For each pair OLD=NEW (e.g. ``dev.gold.sales_store_metrics=dev.semantic.sales_store_metrics``)
every measure that exists in both views is queried grouped by month, month x region and
month x store_name (each only when both views have that dimension) and compared row by row
with a relative tolerance (default 1e-6). Mismatches are printed; the exit code is 1 if
there is any. Run it in DEV before the dashboards switch, and again before PROD does.

Usage:
  python scripts/reconcile_metric_views.py --pair dev.gold.x=dev.semantic.x [--pair ...]
  python scripts/reconcile_metric_views.py --catalog dev        # every view in both schemas
Requires the Databricks CLI on PATH and authentication via env vars or a profile.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from verify_dashboards import _execute as execute_statement
from verify_dashboards import cli, warehouse_by_name

TOLERANCE = 1e-6
GROUPINGS = (("month",), ("month", "region"), ("month", "store_name"))
MAX_REPORTED = 10  # mismatches printed per view and grouping

Row = tuple[Any, ...]


def split_columns(describe_rows: Iterable[Sequence[Any]]) -> tuple[list[str], list[str]]:
    """(dimensions, measures) from ``DESCRIBE TABLE`` rows of a metric view."""
    dimensions: list[str] = []
    measures: list[str] = []
    for name, data_type, *_ in describe_rows:
        if not name or str(name).startswith("#"):
            break  # the detailed table information starts after the columns
        (measures if str(data_type).endswith(" measure") else dimensions).append(str(name))
    return dimensions, measures


def common_groupings(
    old_dimensions: Iterable[str], new_dimensions: Iterable[str]
) -> list[tuple[str, ...]]:
    shared = set(old_dimensions) & set(new_dimensions)
    return [g for g in GROUPINGS if set(g) <= shared]


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


def values_match(old: Any, new: Any, tolerance: float = TOLERANCE) -> bool:
    a, b = _number(old), _number(new)
    if a is None or b is None:
        return a is b
    return abs(a - b) <= tolerance * max(abs(a), abs(b))


def compare(
    old_rows: Iterable[Row],
    new_rows: Iterable[Row],
    keys: int,
    measures: Sequence[str],
    tolerance: float = TOLERANCE,
) -> list[str]:
    """Mismatch messages between two result sets (``keys`` group columns, then measures)."""
    old = {tuple(r[:keys]): tuple(r[keys:]) for r in old_rows}
    new = {tuple(r[:keys]): tuple(r[keys:]) for r in new_rows}
    problems = [f"{key}: only in OLD" for key in sorted(old.keys() - new.keys(), key=str)]
    problems += [f"{key}: only in NEW" for key in sorted(new.keys() - old.keys(), key=str)]
    for key in sorted(old.keys() & new.keys(), key=str):
        for name, a, b in zip(measures, old[key], new[key], strict=True):
            if not values_match(a, b, tolerance):
                problems.append(f"{key}: {name} old={a} new={b}")
    return problems


def grouped_sql(view: str, group: Sequence[str], measures: Sequence[str]) -> str:
    dims = ", ".join(f"`{d}`" for d in group)
    cols = ", ".join(f"MEASURE(`{m}`) AS `{m}`" for m in measures)
    return f"SELECT {dims}, {cols} FROM {view} GROUP BY ALL"


def reconcile_pair(
    old_view: str,
    new_view: str,
    run: Callable[[str], list[Row]],
    tolerance: float = TOLERANCE,
    log: Callable[[str], None] = print,
) -> int:
    """Compare two views; returns the number of mismatches."""
    old_dims, old_measures = split_columns(run(f"DESCRIBE TABLE {old_view}"))
    new_dims, new_measures = split_columns(run(f"DESCRIBE TABLE {new_view}"))
    measures = [m for m in old_measures if m in set(new_measures)]
    for label, only in (
        ("OLD", set(old_measures) - set(new_measures)),
        ("NEW", set(new_measures) - set(old_measures)),
    ):
        if only:
            log(f"[info] measures only in {label}: {', '.join(sorted(only))}")
    groups = common_groupings(old_dims, new_dims)
    if not measures or not groups:
        log(f"[FAIL] {old_view} vs {new_view}: no measure or no common dimension to compare")
        return 1
    failures = 0
    for group in groups:
        old_rows = run(grouped_sql(old_view, group, measures))
        new_rows = run(grouped_sql(new_view, group, measures))
        problems = compare(old_rows, new_rows, len(group), measures, tolerance)
        label = f"{new_view} by {' x '.join(group)} ({len(old_rows)} vs {len(new_rows)} rows)"
        if problems:
            failures += len(problems)
            log(f"[FAIL] {label}: {len(problems)} mismatch(es)")
            for message in problems[:MAX_REPORTED]:
                log(f"       {message}")
        else:
            log(f"[PASS] {label}: {len(measures)} measures equal")
    return failures


def query_all(sql: str, warehouse_id: str) -> list[Row]:
    """Run ``sql`` and return every row (all result chunks) as tuples of strings or None."""
    response = execute_statement(sql, warehouse_id, None, None)
    rows: list[Row] = []
    result = response.get("result", {})
    while True:
        rows += [tuple(r) for r in result.get("data_array") or []]
        link = result.get("next_chunk_internal_link")
        if not link:
            return rows
        result = cli("api", "get", link)


def auto_pairs(catalog: str, gold: str, semantic: str, run: Callable[[str], list[Row]]):
    """Views that exist (by name) in both the gold and the semantic schema."""

    def names(schema: str) -> set[str]:
        return {str(r[1]) for r in run(f"SHOW TABLES IN {catalog}.{schema}")}

    return [
        (f"{catalog}.{gold}.{n}", f"{catalog}.{semantic}.{n}")
        for n in sorted(names(gold) & names(semantic))
    ]


def parse_pairs(values: Iterable[str]) -> list[tuple[str, str]]:
    pairs = []
    for value in values:
        old, sep, new = value.partition("=")
        if not sep or not old or not new:
            raise ValueError(f"--pair must be OLD=NEW, got {value!r}")
        pairs.append((old, new))
    return pairs


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pair", action="append", default=[], help="OLD=NEW view names")
    parser.add_argument("--catalog", help="compare every view present in gold and semantic")
    parser.add_argument("--gold-schema", default="gold")
    parser.add_argument("--semantic-schema", default="semantic")
    parser.add_argument("--tolerance", type=float, default=TOLERANCE)
    args = parser.parse_args(argv)

    warehouse = warehouse_by_name()

    def run(sql: str) -> list[Row]:
        return query_all(sql, warehouse)

    pairs = parse_pairs(args.pair)
    if args.catalog:
        pairs = [*pairs, *auto_pairs(args.catalog, args.gold_schema, args.semantic_schema, run)]
    if not pairs:
        parser.error("give --pair OLD=NEW or --catalog")
    failures = sum(reconcile_pair(old, new, run, args.tolerance) for old, new in pairs)
    print(f"{failures} mismatch(es) in {len(pairs)} view pair(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
