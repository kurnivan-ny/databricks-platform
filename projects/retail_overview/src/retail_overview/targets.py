"""The versioned KPI target file (``src/targets/kpi_targets.yml``) and its table.

One row per KPI, scope and period holds the target, its status (``proposed`` = derived from the
data, ``placeholder`` or ``agreed``), the store health-score weight and floor, and the alert
thresholds. The ``load-targets`` job task
replaces ``gold.retail_overview_kpi_target`` with the file on every run, so Git is the history and
the gold SQL joins the table instead of repeating numbers.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from platform_common.identifiers import qualified_name, validate_identifier

TABLE = "retail_overview_kpi_target"
STATUSES = ("proposed", "placeholder", "agreed")
SCOPES = ("store", "company")
DIRECTIONS = ("up", "down")
# date range a "default" period covers
DEFAULT_START, DEFAULT_END = date(1900, 1, 1), date(9999, 12, 31)

COLUMNS: tuple[tuple[str, str], ...] = (
    ("kpi_name", "STRING"),
    ("kpi_label", "STRING"),
    ("scope", "STRING"),
    ("period", "STRING"),
    ("period_start", "DATE"),
    ("period_end", "DATE"),
    ("target_value", "DOUBLE"),
    ("direction", "STRING"),
    ("status", "STRING"),
    ("health_weight", "DOUBLE"),
    ("health_floor", "DOUBLE"),
    ("alert_rule", "STRING"),
    ("alert_warning", "DOUBLE"),
    ("alert_critical", "DOUBLE"),
    ("note", "STRING"),
)
COMMENT = (
    "KPI targets, store health-score weights and business-alert thresholds, loaded from the "
    "versioned file projects/retail_overview/src/targets/kpi_targets.yml on every run. One row per "
    "KPI, scope and period; status proposed or placeholder = not yet agreed."
)
_KEYS = {
    "kpi",
    "label",
    "scope",
    "period",
    "target",
    "direction",
    "status",
    "health_weight",
    "health_floor",
    "alert_rule",
    "alert_warning",
    "alert_critical",
    "note",
}
_PERIOD = re.compile(r"^(default|\d{4}|\d{4}-(0[1-9]|1[0-2]))$")
_RULE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def period_bounds(period: str) -> tuple[date, date]:
    """First and last day of a period: ``default``, a year (``2027``) or a month (``2027-03``)."""
    if period == "default":
        return DEFAULT_START, DEFAULT_END
    if len(period) == 4:
        return date(int(period), 1, 1), date(int(period), 12, 31)
    year, month = int(period[:4]), int(period[5:7])
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return date(year, month, 1), date.fromordinal(nxt.toordinal() - 1)


def load_file(path: str | Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    rows = data.get("kpis")
    if not isinstance(rows, list):
        raise ValueError(f"{path}: 'kpis' must be a list")
    return rows


def validate(rows: Sequence[dict[str, Any]]) -> list[str]:
    """Problems with the target file (empty when valid); checked in unit tests and at run time."""
    problems: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    rule_ids: set[tuple[str, str, str]] = set()
    weights: dict[tuple[str, str], float] = {}
    for index, row in enumerate(rows):
        label = f"row {index + 1} ({row.get('kpi')!r})"
        unknown = set(row) - _KEYS
        if unknown:
            problems.append(f"{label}: unknown keys {sorted(unknown)}")
        try:
            validate_identifier(str(row.get("kpi")))
        except ValueError:
            problems.append(f"{label}: kpi must be a snake_case identifier")
        scope, period = row.get("scope"), str(row.get("period"))
        if scope not in SCOPES:
            problems.append(f"{label}: scope must be one of {SCOPES}")
        if not _PERIOD.match(period):
            problems.append(f"{label}: period must be default, YYYY or YYYY-MM")
        if row.get("status") not in STATUSES:
            problems.append(f"{label}: status must be one of {STATUSES}")
        if row.get("direction") not in DIRECTIONS:
            problems.append(f"{label}: direction must be one of {DIRECTIONS}")
        key = (str(row.get("kpi")), str(scope), period)
        if key in seen:
            problems.append(f"{label}: kpi, scope and period are listed twice")
        seen.add(key)
        if not isinstance(row.get("target"), (int, float)) or isinstance(row.get("target"), bool):
            problems.append(f"{label}: target must be a number")
            continue
        sign = 1 if row.get("direction") == "up" else -1
        weight, floor = row.get("health_weight"), row.get("health_floor")
        if (weight is None) != (floor is None):
            problems.append(f"{label}: health_weight and health_floor go together")
        if weight is not None and floor is not None:
            if not 0 < weight <= 1:
                problems.append(f"{label}: health_weight must be above 0 and at most 1")
            if sign * (row["target"] - floor) <= 0:
                problems.append(f"{label}: health_floor must be on the bad side of the target")
            weights[(str(scope), period)] = weights.get((str(scope), period), 0.0) + weight
        rule = row.get("alert_rule")
        warning, critical = row.get("alert_warning"), row.get("alert_critical")
        if rule is None:
            if warning is not None or critical is not None:
                problems.append(f"{label}: alert thresholds need an alert_rule")
        else:
            if not _RULE.match(str(rule)):
                problems.append(f"{label}: alert_rule must be UPPER_SNAKE_CASE")
            if warning is None or critical is None:
                problems.append(f"{label}: an alert rule needs alert_warning and alert_critical")
            elif sign * (warning - critical) <= 0:
                problems.append(f"{label}: alert_critical must be worse than alert_warning")
            if (str(scope), str(rule), period) in rule_ids:
                problems.append(f"{label}: alert_rule {rule} is defined twice for the period")
            rule_ids.add((str(scope), str(rule), period))
    for (scope, period), total in weights.items():
        if abs(total - 1.0) > 1e-9:
            problems.append(f"health weights of scope {scope}, period {period} add up to {total}")
    return problems


def to_rows(rows: Sequence[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """The file rows in table column order, with the date range of each period."""
    out = []
    for row in rows:
        start, end = period_bounds(str(row["period"]))
        out.append(
            (
                row["kpi"],
                row.get("label"),
                row["scope"],
                str(row["period"]),
                start,
                end,
                float(row["target"]),
                row["direction"],
                row["status"],
                _float(row.get("health_weight")),
                _float(row.get("health_floor")),
                row.get("alert_rule"),
                _float(row.get("alert_warning")),
                _float(row.get("alert_critical")),
                row.get("note"),
            )
        )
    return out


def _float(value: Any) -> float | None:
    return None if value is None else float(value)


def create_table_sql(catalog: str, schema: str) -> str:
    columns = ", ".join(f"`{name}` {kind}" for name, kind in COLUMNS)
    return (
        f"CREATE OR REPLACE TABLE {qualified_name(catalog, schema, TABLE)} ({columns}) "
        f"COMMENT '{COMMENT}'"
    )


def write_targets(spark: Any, catalog: str, schema: str, rows: Sequence[dict[str, Any]]) -> int:
    """Replace the target table with the file's rows; returns the row count."""
    problems = validate(rows)
    if problems:
        raise ValueError("kpi_targets.yml: " + "; ".join(problems))
    spark.sql(create_table_sql(catalog, schema))
    frame = spark.createDataFrame(to_rows(rows), ", ".join(f"{n} {t}" for n, t in COLUMNS))
    frame.write.mode("append").insertInto(qualified_name(catalog, schema, TABLE))
    return len(rows)


def load_and_write(
    spark: Any, catalog: str, schema: str, path: str | Path, log: Callable[[str], None] = print
) -> int:
    count = write_targets(spark, catalog, schema, load_file(path))
    log(f"loaded {count} KPI target row(s) into {qualified_name(catalog, schema, TABLE)}")
    return count
