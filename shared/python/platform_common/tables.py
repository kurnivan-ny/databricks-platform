"""Config-driven table builder: SQL holds the logic, a YAML registry drives execution.

Every table is a plain managed Delta table (no streaming tables, no Lakeflow pipeline).
Bronze is loaded by ``platform_common.ingestion``; this module builds the layers after it
(silver, gold) from SQL. A project keeps ``SELECT`` statements in ``.sql`` files and lists
its tables, in build order, in a registry such as ``projects/sales/src/tables/tables.yml``::

    settings:
      catalog: catalog                       # value key for the catalog
      schemas: {bronze: bronze_schema, silver: silver_schema, gold: gold_schema}
    tables:
      - name: sales_transaction_lines        # silver: upsert by key
        layer: silver
        sql: silver/sales_transaction_lines.sql
        write: merge
        keys: [txn_id, line_no]
        expect_or_drop: {positive_quantity: "quantity > 0"}
      - name: sales_store_daily              # gold: full rebuild
        layer: gold
        sql: gold/sales_store_daily.sql
        write: replace
        column_tags: {region: {row_scope: region}, cogs: {sensitivity: confidential}}

Write modes
  replace           CREATE OR REPLACE TABLE ... AS SELECT
  scd2              Slowly changing dimension type 2 on ``keys``: one row per version with
                    valid_from / valid_to / is_current / row_hash. A change in any non-key
                    column closes the current version (valid_to) and inserts a new one;
                    valid_from is the ``effective_from`` source column (else build time).
                    A key missing from the source gets its current version closed unless
                    ``delete_missing: false``. Unchanged rows are left alone.
  merge             MERGE on ``keys``; rows missing from the source are deleted unless
                    ``delete_missing: false``. Columns added to the SELECT are added to
                    the table (MERGE WITH SCHEMA EVOLUTION)

Expectations (SQL boolean expressions; NULL counts as a violation)
  expect            count and report violations, keep the rows
  expect_or_drop    exclude violating rows. They go to ONE table per catalog,
                    ``<catalog>.ops.quarantine`` (project, table_name, failed_rules,
                    row_json = the whole row as JSON, _quarantined_at). Each build replaces
                    that table's previous rows, so it holds the latest build's rejects.
                    Why one table: the Free Edition metastore allows 500 tables, views and
                    metric views, and a quarantine table per silver table used ~77 of them.
                    The table is confidential (rows can hold cost or cash columns) and sits
                    in ``ops``, which only admins can read. Projects build one after another
                    (the daily jobs run in sequence), so the delete and insert per table
                    never race with another project.
  expect_or_fail    abort the build if any row violates the rule

Column tags (``column_tags``) are Unity Catalog governed tags set after every build; ABAC
policies (``platform_common.governance``) match them. Tags survive ``CREATE OR REPLACE``.
Tag the generated ``*_py`` columns too when their source column is tagged.

Last year (``prior_year``) adds ``<column>_py`` for the listed columns, so no SELECT has to
hand-write a self-join::

      - name: fct_sales_store_day
        layer: gold
        sql: gold/fct_sales_store_day.sql
        write: replace
        prior_year:
          keys: [store_id, channel]     # the row's identity apart from the date
          date: business_date           # the column shifted back
          offset: 364 days              # or "12 months"; 364 days keeps the weekday
          columns: [net_sales, cogs]    # each gets <column>_py

The builder wraps the SELECT: ``WITH _cur AS (<select>) SELECT c.*, p.<col> AS <col>_py``
``FROM _cur c LEFT JOIN _cur p`` on equal keys and ``p.date = c.date - offset``. A row with
no match one year earlier gets NULL, which the metric views read as "no last-year data".

SQL files may use ``${catalog}`` and ``${<schema key>}`` placeholders, rendered from the
values passed in (identifiers only). Tables are built in registry order, so a table may
only read tables listed before it.

A top-level ``retire:`` list names tables or views this project no longer builds (after a
rename); they are dropped at the end of a build of their layer (bronze ones with silver;
``platform_common.retire``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from platform_common.identifiers import qualified_name, validate_identifier
from platform_common.retire import Retired, drop_retired, parse_retired, validate_retired
from platform_common.templating import placeholders, render

WRITE_MODES = frozenset({"replace", "merge", "scd2"})
SCD2_COLUMNS = ("valid_from", "valid_to", "is_current", "row_hash")
EXPECTATION_KEYS = ("expect", "expect_or_drop", "expect_or_fail")
QUARANTINE_SCHEMA = "ops"
QUARANTINE_TABLE = "quarantine"
QUARANTINE_COMMENT = (
    "Rows dropped by silver expect_or_drop rules, latest build per table. "
    "row_json holds the whole row, so the table is confidential."
)
_LINE_COMMENT = re.compile(r"--[^\n]*")
_TAG_TEXT = re.compile(r"[A-Za-z0-9_.-]+")
_OFFSET = re.compile(r"^\s*(\d+)\s+(month|months|day|days)\s*$")
PRIOR_YEAR_KEYS = frozenset({"keys", "date", "offset", "columns"})


@dataclass(frozen=True)
class PriorYear:
    """``prior_year`` of a table: which columns get a last-year value and how to find it."""

    keys: tuple[str, ...]
    date: str
    offset: str
    columns: tuple[str, ...]

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> PriorYear:
        unknown = set(raw) - PRIOR_YEAR_KEYS
        if unknown:
            raise ValueError(f"prior_year: unknown keys {sorted(unknown)}")
        return cls(
            keys=tuple(raw.get("keys") or ()),
            date=str(raw.get("date") or ""),
            offset=str(raw.get("offset") or "12 months"),
            columns=tuple(raw.get("columns") or ()),
        )

    def shifted_date(self, alias: str) -> str:
        """``alias.date`` moved back by the offset (``add_months`` or ``date_add``)."""
        amount, unit = _OFFSET.match(self.offset).groups()  # validated before use
        column = f"{alias}.`{self.date}`"
        if unit.startswith("month"):
            return f"add_months({column}, -{amount})"
        return f"date_add({column}, -{amount})"


@dataclass(frozen=True)
class TableSpec:
    name: str
    layer: str
    write: str
    comment: str = ""
    sql: str | None = None  # path relative to the registry file
    keys: tuple[str, ...] = ()
    delete_missing: bool = True
    effective_from: str | None = None  # scd2: source timestamp a version starts at
    expect: dict[str, str] = field(default_factory=dict)
    expect_or_drop: dict[str, str] = field(default_factory=dict)
    expect_or_fail: dict[str, str] = field(default_factory=dict)
    column_tags: dict[str, dict[str, str]] = field(default_factory=dict)
    prior_year: PriorYear | None = None


@dataclass(frozen=True)
class Registry:
    base_dir: Path
    catalog_key: str
    schema_keys: dict[str, str]  # layer -> value key
    tables: tuple[TableSpec, ...]
    retire: tuple[Retired, ...] = ()  # objects this project no longer builds (dropped)

    @property
    def value_keys(self) -> list[str]:
        return [self.catalog_key, *self.schema_keys.values()]

    def layers(self) -> list[str]:
        return list(self.schema_keys)


@dataclass(frozen=True)
class BuildResult:
    table: str
    write: str
    rows_written: int | None = None
    quarantined: int = 0
    warnings: dict[str, int] = field(default_factory=dict)


class ExpectationFailed(RuntimeError):
    """An ``expect_or_fail`` rule was violated; nothing was written for that table."""


# --------------------------------------------------------------------------- registry


def parse_registry(data: Mapping[str, Any], base_dir: str | Path) -> Registry:
    settings = data.get("settings") or {}
    known = set(TableSpec.__dataclass_fields__)
    tables = []
    for raw in data.get("tables") or []:
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"table {raw.get('name')!r}: unknown keys {sorted(unknown)}")
        values = dict(raw)
        values["keys"] = tuple(values.get("keys") or ())
        for key in EXPECTATION_KEYS:
            values[key] = dict(values.get(key) or {})
        values["column_tags"] = {
            column: dict(tags or {}) for column, tags in (values.get("column_tags") or {}).items()
        }
        if values.get("prior_year") is not None:
            values["prior_year"] = PriorYear.parse(values["prior_year"])
        tables.append(TableSpec(**values))
    return Registry(
        base_dir=Path(base_dir),
        catalog_key=settings.get("catalog", "catalog"),
        schema_keys=dict(settings.get("schemas") or {}),
        tables=tuple(tables),
        retire=parse_retired(data.get("retire")),
    )


def load_registry(path: str | Path) -> Registry:
    import yaml  # PyYAML is preinstalled on Databricks runtimes; in requirements-dev locally

    path = Path(path)
    with path.open(encoding="utf-8") as handle:
        return parse_registry(yaml.safe_load(handle) or {}, path.parent)


def _check_identifier(label: str, value: str, problems: list[str]) -> None:
    try:
        validate_identifier(value)
    except ValueError as exc:
        problems.append(f"{label}: {exc}")


def validate_registry(registry: Registry) -> list[str]:
    """Return a list of problems (empty when valid). Runs locally in unit tests and
    again at build time, before anything touches the workspace."""
    problems: list[str] = []
    allowed = set(registry.value_keys)
    seen: set[str] = set()
    if not registry.tables:
        problems.append("registry defines no tables")
    for spec in registry.tables:
        label = f"table {spec.name!r}"
        _check_identifier(label, spec.name, problems)
        if spec.name in seen:
            problems.append(f"{label}: duplicate name")
        seen.add(spec.name)
        if spec.layer not in registry.schema_keys:
            problems.append(f"{label}: unknown layer {spec.layer!r}")
        if spec.write not in WRITE_MODES:
            problems.append(f"{label}: unknown write mode {spec.write!r}")
        if not spec.sql:
            problems.append(f"{label}: 'sql' is required")
        if spec.write in ("merge", "scd2"):
            if not spec.keys:
                problems.append(f"{label}: {spec.write} needs 'keys'")
            for key in spec.keys:
                _check_identifier(f"{label} key", key, problems)
        if spec.effective_from:
            _check_identifier(f"{label} effective_from", spec.effective_from, problems)
            if spec.write != "scd2":
                problems.append(f"{label}: effective_from is only for write: scd2")
        if "'" in spec.comment or "\\" in spec.comment:
            problems.append(f"{label}: comment must not contain quotes or backslashes")
        if spec.sql:
            sql_file = registry.base_dir / spec.sql
            if not sql_file.is_file():
                problems.append(f"{label}: SQL file {spec.sql!r} not found")
            else:
                text = sql_file.read_text(encoding="utf-8")
                unknown = placeholders(text) - allowed
                if unknown:
                    problems.append(f"{label}: unknown placeholders {sorted(unknown)}")
                code = _LINE_COMMENT.sub("", text).strip().rstrip(";")
                if ";" in code:
                    problems.append(f"{label}: SQL file must contain a single SELECT statement")
        for column, tags in spec.column_tags.items():
            _check_identifier(f"{label} tagged column", column, problems)
            if not tags:
                problems.append(f"{label}: column {column!r} has no tags")
            for tag in (str(part) for pair in tags.items() for part in pair):
                if not _TAG_TEXT.fullmatch(tag):
                    problems.append(f"{label}: invalid tag {tag!r} on {column!r}")
        for key in EXPECTATION_KEYS:
            for rule, constraint in getattr(spec, key).items():
                _check_identifier(f"{label} rule", rule, problems)
                if not isinstance(constraint, str) or not constraint.strip():
                    problems.append(f"{label}: expectation {rule!r} has an empty constraint")
        if spec.prior_year:
            _validate_prior_year(label, spec.prior_year, problems)
    problems += validate_retired(
        registry.retire,
        registry.layers(),
        built=[(spec.layer, spec.name) for spec in registry.tables],
    )
    return problems


def _validate_prior_year(label: str, prior: PriorYear, problems: list[str]) -> None:
    label = f"{label} prior_year"
    if not prior.date:
        problems.append(f"{label}: 'date' is required")
    else:
        _check_identifier(f"{label} date", prior.date, problems)
    if not prior.columns:
        problems.append(f"{label}: 'columns' is required")
    if not _OFFSET.match(prior.offset):
        problems.append(f"{label}: offset must look like '12 months' or '364 days'")
    for column in (*prior.keys, *prior.columns):
        _check_identifier(f"{label} column", column, problems)
    if prior.date in prior.keys or prior.date in prior.columns:
        problems.append(f"{label}: the date column must not be a key or a column")


# --------------------------------------------------------------------------- SQL text


def table_name(registry: Registry, spec: TableSpec, values: Mapping[str, str]) -> str:
    return qualified_name(
        values[registry.catalog_key], values[registry.schema_keys[spec.layer]], spec.name
    )


def render_select(registry: Registry, spec: TableSpec, values: Mapping[str, str]) -> str:
    text = (registry.base_dir / str(spec.sql)).read_text(encoding="utf-8")
    select = render(text, values).strip().rstrip(";")
    return prior_year_sql(select, spec.prior_year) if spec.prior_year else select


def prior_year_sql(select: str, prior: PriorYear) -> str:
    """Wrap ``select`` so each ``prior.columns`` gets ``<column>_py`` from one year earlier."""
    on = [f"c.`{k}` <=> p.`{k}`" for k in prior.keys]
    on.append(f"p.`{prior.date}` = {prior.shifted_date('c')}")
    py_columns = ", ".join(f"p.`{c}` AS `{c}_py`" for c in prior.columns)
    return (
        f"WITH _cur AS (\n{select}\n)\n"
        f"SELECT c.*, {py_columns}\n"
        "FROM _cur AS c\n"
        f"LEFT JOIN _cur AS p ON {' AND '.join(on)}"
    )


def column_tag_sql(target: str, column: str, tags: Mapping[str, str]) -> str:
    pairs = ", ".join(f"'{key}' = '{value}'" for key, value in tags.items())
    return f"ALTER TABLE {target} ALTER COLUMN `{column}` SET TAGS ({pairs})"


def scd2_stage_sql(
    view: str, source: str, keys: Iterable[str], columns: Iterable[str], effective_from: str | None
) -> str:
    """The source rows as new versions: hash of the tracked columns, open validity."""
    keys = list(keys)
    tracked = [c for c in columns if c not in keys and c != effective_from]
    start = f"CAST(`{effective_from}` AS TIMESTAMP)" if effective_from else "current_timestamp()"
    row_hash = "sha2(to_json(struct(" + ", ".join(f"`{c}`" for c in tracked) + ")), 256)"
    return (
        f"CREATE OR REPLACE TEMP VIEW {view} AS SELECT *, {start} AS valid_from, "
        "CAST(NULL AS TIMESTAMP) AS valid_to, TRUE AS is_current, "
        f"{row_hash} AS row_hash FROM {source}"
    )


def scd2_merge_sql(
    target: str, view: str, keys: Iterable[str], columns: Iterable[str], close_missing: bool
) -> str:
    """Close the current version of changed keys and insert their new version (SCD Type 2).

    Changed keys appear twice in the source: once with their key (matches the current
    version, which is closed) and once with a NULL merge key (never matches, so it is
    inserted as the new current version). Unchanged keys match with an equal hash: no-op.
    """
    keys = list(keys)
    merge_keys = ", ".join(f"s.`{k}` AS `_mk_{k}`" for k in keys)
    null_keys = ", ".join(f"NULL AS `_mk_{k}`" for k in keys)
    join = " AND ".join(f"c.`{k}` <=> s.`{k}`" for k in keys)
    on = " AND ".join(f"t.`{k}` <=> s.`_mk_{k}`" for k in keys)
    cols = [*columns, *SCD2_COLUMNS]
    statement = (
        f"MERGE INTO {target} AS t USING ("
        f"SELECT {merge_keys}, s.* FROM {view} AS s "
        f"UNION ALL SELECT {null_keys}, s.* FROM {view} AS s "
        f"JOIN {target} AS c ON {join} AND c.is_current WHERE c.row_hash <> s.row_hash"
        f") AS s ON {on} AND t.is_current "
        "WHEN MATCHED AND t.row_hash <> s.row_hash "
        "THEN UPDATE SET is_current = FALSE, valid_to = s.valid_from "
        f"WHEN NOT MATCHED THEN INSERT ({', '.join(f'`{c}`' for c in cols)}) "
        f"VALUES ({', '.join(f's.`{c}`' for c in cols)})"
    )
    if close_missing:
        statement += (
            " WHEN NOT MATCHED BY SOURCE AND t.is_current "
            "THEN UPDATE SET is_current = FALSE, valid_to = current_timestamp()"
        )
    return statement


def violation_count_sql(view: str, constraint: str) -> str:
    return f"SELECT COUNT(*) FROM {view} WHERE NOT COALESCE(({constraint}), FALSE)"


def passing_predicate(rules: Mapping[str, str]) -> str:
    return " AND ".join(f"COALESCE(({c}), FALSE)" for c in rules.values()) or "TRUE"


def failed_rules_expr(rules: Mapping[str, str]) -> str:
    parts = [f"IF(COALESCE(({c}), FALSE), NULL, '{name}')" for name, c in rules.items()]
    return f"filter(array({', '.join(parts)}), x -> x IS NOT NULL)"


def merge_sql(target: str, source_view: str, keys: Iterable[str], delete_missing: bool) -> str:
    condition = " AND ".join(f"t.`{k}` <=> s.`{k}`" for k in keys)
    statement = (
        f"MERGE WITH SCHEMA EVOLUTION INTO {target} AS t USING {source_view} AS s ON {condition} "
        "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
    )
    if delete_missing:
        statement += " WHEN NOT MATCHED BY SOURCE THEN DELETE"
    return statement


# --------------------------------------------------------------------------- execution


def _scalar(spark: Any, sql: str) -> int:
    return int(spark.sql(sql).collect()[0][0])


def sql_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def quarantine_table(catalog: str) -> str:
    return qualified_name(catalog, QUARANTINE_SCHEMA, QUARANTINE_TABLE)


def ensure_quarantine_table(spark: Any, quarantine: str) -> None:
    """Create ``<catalog>.ops.quarantine`` once; the table is tagged confidential (idempotent)."""
    spark.sql(
        f"CREATE TABLE IF NOT EXISTS {quarantine} (project STRING, table_name STRING, "
        "failed_rules ARRAY<STRING>, row_json STRING, _quarantined_at TIMESTAMP) "
        f"COMMENT {sql_string(QUARANTINE_COMMENT)}"
    )
    # A table tag, not a column tag: the mask policy matches DECIMAL columns by tag, and
    # row_json is text. Viewers cannot read ``ops`` at all.
    spark.sql(f"ALTER TABLE {quarantine} SET TAGS ('sensitivity' = 'confidential')")


def drop_legacy_quarantine_table(spark: Any, target: str) -> None:
    """Self-cleaning migration: drop the old ``<table>_quarantine`` table of ``target``.

    Quarantine used to be one table per silver table; that used ~77 of the 500 objects the
    Free Edition metastore allows. The first build of each table after the change frees its
    slot. Idempotent: a no-op once the table is gone (and for tables that never had one).
    """
    spark.sql(f"DROP TABLE IF EXISTS {target[:-1]}_quarantine`")


def _apply_expectations(
    spark: Any,
    spec: TableSpec,
    target: str,
    stage_view: str,
    log: Callable[[str], None],
    catalog_key: str,
    values: Mapping[str, str],
    project: str,
) -> tuple[str, int, dict[str, int]]:
    """Enforce expectations on ``stage_view``; returns (view to write, quarantined, warnings)."""
    for rule, constraint in spec.expect_or_fail.items():
        bad = _scalar(spark, violation_count_sql(stage_view, constraint))
        if bad:
            raise ExpectationFailed(f"{target}: {bad} row(s) violate {rule!r} ({constraint})")

    warnings = {}
    for rule, constraint in spec.expect.items():
        bad = _scalar(spark, violation_count_sql(stage_view, constraint))
        if bad:
            warnings[rule] = bad
            log(f"WARN {target}: {bad} row(s) violate {rule!r} ({constraint}); rows kept")

    if not spec.expect_or_drop:
        return stage_view, 0, warnings

    rules = spec.expect_or_drop
    quarantine = quarantine_table(values[catalog_key])
    table = target.replace("`", "")
    rejected = (
        f"SELECT {sql_string(project)}, {sql_string(table)}, "
        f"{failed_rules_expr(rules)}, to_json(struct(*)), current_timestamp() "
        f"FROM {stage_view} WHERE NOT ({passing_predicate(rules)})"
    )
    # Tables are recomputed in full each build, so ops.quarantine keeps the rejects of the
    # *latest* build of each table: delete its old rows, then append (no duplicates over time).
    ensure_quarantine_table(spark, quarantine)
    spark.sql(f"DELETE FROM {quarantine} WHERE table_name = {sql_string(table)}")
    spark.sql(f"INSERT INTO {quarantine} {rejected}")
    quarantined = _scalar(
        spark, f"SELECT COUNT(*) FROM {quarantine} WHERE table_name = {sql_string(table)}"
    )
    if quarantined:
        log(f"{target}: {quarantined} row(s) rejected -> {quarantine}")
    valid_view = f"{stage_view}_valid"
    spark.sql(
        f"CREATE OR REPLACE TEMP VIEW {valid_view} AS "
        f"SELECT * FROM {stage_view} WHERE {passing_predicate(rules)}"
    )
    return valid_view, quarantined, warnings


def _add_missing_columns(spark: Any, target: str, source_view: str) -> None:
    """Add columns the select now returns to an existing SCD2 table (new attributes).

    The SCD2 merge lists its columns, so it cannot evolve the schema itself. Old versions get
    NULL; the changed row hash then opens one new version per key.
    """
    present = {c.lower() for c in spark.table(target.replace("`", "")).columns}
    added = [(n, t) for n, t in spark.table(source_view).dtypes if n.lower() not in present]
    if added:
        columns = ", ".join(f"`{n}` {t}" for n, t in added)
        spark.sql(f"ALTER TABLE {target} ADD COLUMNS ({columns})")


def build_table(
    spark: Any,
    registry: Registry,
    spec: TableSpec,
    values: Mapping[str, str],
    log: Callable[[str], None] = print,
    project: str = "",
) -> BuildResult:
    target = table_name(registry, spec, values)
    stage_view = f"_stage_{spec.name}"

    spark.sql(
        f"CREATE OR REPLACE TEMP VIEW {stage_view} AS {render_select(registry, spec, values)}"
    )

    if spec.layer == "silver" or spec.expect_or_drop:
        drop_legacy_quarantine_table(spark, target)
    write_view, quarantined, warnings = _apply_expectations(
        spark, spec, target, stage_view, log, registry.catalog_key, values, project
    )
    rows = _scalar(spark, f"SELECT COUNT(*) FROM {write_view}")
    exists = spark.catalog.tableExists(target.replace("`", ""))

    if spec.write == "scd2":
        columns = list(spark.table(write_view).columns)
        versions = f"{stage_view}_scd2"
        spark.sql(scd2_stage_sql(versions, write_view, spec.keys, columns, spec.effective_from))
        if exists:
            _add_missing_columns(spark, target, write_view)
            spark.sql(scd2_merge_sql(target, versions, spec.keys, columns, spec.delete_missing))
        else:
            spark.sql(f"CREATE OR REPLACE TABLE {target} AS SELECT * FROM {versions}")
    elif spec.write == "replace" or not exists:
        spark.sql(f"CREATE OR REPLACE TABLE {target} AS SELECT * FROM {write_view}")
    else:
        spark.sql(merge_sql(target, write_view, spec.keys, spec.delete_missing))
    if spec.comment:
        spark.sql(f"COMMENT ON TABLE {target} IS '{spec.comment}'")
    for column, tags in spec.column_tags.items():
        spark.sql(column_tag_sql(target, column, tags))
    log(f"{target}: {spec.write} ({rows} source rows, {quarantined} quarantined)")
    return BuildResult(target, spec.write, rows, quarantined, warnings)


def build_tables(
    spark: Any,
    registry_path: str | Path,
    values: Mapping[str, str],
    layers: Iterable[str] | None = None,
    log: Callable[[str], None] = print,
    project: str = "",
) -> list[BuildResult]:
    """Validate the registry, then build its tables (optionally only some layers) in order."""
    registry = load_registry(registry_path)
    problems = validate_registry(registry)
    if problems:
        raise ValueError("invalid table registry:\n  " + "\n  ".join(problems))
    missing = [k for k in registry.value_keys if k not in values]
    if missing:
        raise KeyError(f"missing values for {missing}")
    wanted = set(layers) if layers else set(registry.layers())
    unknown = wanted - set(registry.layers())
    if unknown:
        raise ValueError(f"unknown layer(s) {sorted(unknown)}")
    results = [
        build_table(spark, registry, spec, values, log, project)
        for spec in registry.tables
        if spec.layer in wanted
    ]
    # Retired objects of the layers just built go last, once their replacements exist.
    # Bronze is loaded by ingestion, not built here: its retired tables go with silver.
    schemas = {f"{layer}_schema": values[key] for layer, key in registry.schema_keys.items()}
    drop_retired(
        spark,
        [
            item
            for item in registry.retire
            if item.schema in wanted or (item.schema == "bronze" and "silver" in wanted)
        ],
        values[registry.catalog_key],
        schemas,
        log,
    )
    return results
