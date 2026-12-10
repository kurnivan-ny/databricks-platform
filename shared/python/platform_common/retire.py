"""Retired objects: tables and views a project no longer builds, dropped by its own job.

Renaming or removing an entry in ``tables.yml`` (or a metric view file) does not drop the
old object, so it would stay behind, stale. A ``retire:`` list names such objects; the
job drops each one ``IF EXISTS`` after it has built the new ones, and logs it::

    retire:
      - {schema: gold, name: sales_store_daily, type: table}
      - {schema: gold, name: sales_store_metrics, type: view}

``schema`` is a logical schema (``bronze``, ``silver``, ``gold``, ``semantic``); its value
comes from ``<schema>_schema`` in the job's values, so DEV and PROD resolve their own.
Where it is read:

* ``src/tables/tables.yml`` (top-level ``retire:``): dropped by ``build-tables`` at the
  end of a run that builds that layer (gold objects after the gold build).
* ``src/metric_views/retire.yml``: dropped by ``publish-metric-views`` after publishing.

Add an entry only after the replacement is live and reconciled
(``scripts/reconcile_metric_views.py``); remove it again once PROD has run it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from platform_common.identifiers import qualified_name, validate_identifier

RETIRE_TYPES = {"table": "TABLE", "view": "VIEW"}
RETIRE_KEYS = frozenset({"schema", "name", "type"})


@dataclass(frozen=True)
class Retired:
    schema: str  # logical schema: bronze | silver | gold | semantic
    name: str
    type: str = "table"  # table | view

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> Retired:
        if not isinstance(raw, Mapping):
            raise ValueError(f"retire: each entry must be a mapping, got {raw!r}")
        unknown = set(raw) - RETIRE_KEYS
        if unknown:
            raise ValueError(f"retire {raw.get('name')!r}: unknown keys {sorted(unknown)}")
        return cls(
            schema=str(raw.get("schema", "")),
            name=str(raw.get("name", "")),
            type=str(raw.get("type", "table")),
        )

    @property
    def value_key(self) -> str:
        return f"{self.schema}_schema"


def parse_retired(raw: Iterable[Mapping[str, Any]] | None) -> tuple[Retired, ...]:
    return tuple(Retired.parse(entry) for entry in raw or [])


def validate_retired(
    retired: Iterable[Retired],
    allowed_schemas: Iterable[str],
    built: Iterable[tuple[str, str]] = (),
) -> list[str]:
    """Problems with a ``retire:`` list (empty when valid).

    ``built`` holds the ``(schema, name)`` pairs the same config still creates: retiring one
    of them would drop what the job just built.
    """
    problems: list[str] = []
    allowed, built = set(allowed_schemas), set(built)
    seen: set[tuple[str, str]] = set()
    for item in retired:
        label = f"retire {item.schema}.{item.name}"
        for part in (item.schema, item.name):
            try:
                validate_identifier(part)
            except ValueError as exc:
                problems.append(f"{label}: {exc}")
        if item.schema not in allowed:
            problems.append(f"{label}: schema must be one of {sorted(allowed)}")
        if item.type not in RETIRE_TYPES:
            problems.append(f"{label}: type must be one of {sorted(RETIRE_TYPES)}")
        if (item.schema, item.name) in built:
            problems.append(f"{label}: still built by this project; remove it from retire")
        if (item.schema, item.name) in seen:
            problems.append(f"{label}: listed twice")
        seen.add((item.schema, item.name))
    return problems


def drop_sql(item: Retired, catalog: str, values: Mapping[str, str]) -> str:
    if item.value_key not in values:
        raise KeyError(f"retire {item.schema}.{item.name}: no value for {item.value_key!r}")
    target = qualified_name(catalog, values[item.value_key], item.name)
    return f"DROP {RETIRE_TYPES[item.type]} IF EXISTS {target}"


def drop_retired(
    spark: Any,
    retired: Iterable[Retired],
    catalog: str,
    values: Mapping[str, str],
    log: Callable[[str], None] = print,
) -> list[str]:
    """Drop each retired object (``IF EXISTS``); returns the statements run."""
    run = []
    for item in retired:
        statement = drop_sql(item, catalog, values)
        spark.sql(statement)
        run.append(statement)
        log(f"retired {item.type} {statement.rsplit(' ', 1)[-1]}")
    return run
