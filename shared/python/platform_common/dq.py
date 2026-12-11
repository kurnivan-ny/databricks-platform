"""Data-quality measurement with Databricks Labs DQX, driven by a YAML rule file.

A project lists DQX checks per table, e.g. ``projects/sales/src/quality/dq_checks.yml``::

    settings:
      catalog: catalog
      schemas: {bronze: bronze_schema, silver: silver_schema, gold: gold_schema}
    tables:
      - table: sales_pos_transactions
        layer: bronze
        checks:
          - name: store_id_present          # required, unique per table
            description: Every receipt has a store   # required, plain language
            dimension: completeness         # required, one of DIMENSIONS
            criticality: error              # error | warn
            check:
              function: is_not_null         # any DQX check function
              arguments: {column: store_id}

``checks`` entries are DQX metadata checks. ``description`` and ``dimension`` are ours (shown
on the dashboard and stripped before DQX sees the check); the rest goes to DQX unchanged
(after ``${catalog}`` / ``${<schema key>}`` placeholders in the file are rendered, e.g.
for ``foreign_key`` ``ref_table``). DQX quirk: in ``is_in_list`` a bare string is a
*column*, so string literals are quoted: ``allowed: ["'SALE'", "'RETURN'"]``.

Tables are never changed. For every rule the run records rows checked, rows failed and a
status in ``ops.dq_results`` (PASS, WARN = a warn rule has failures, FAIL = an error rule
has failures, ERROR = the check could not run), plus up to ``SAMPLE_ROWS`` failing rows per
rule in ``ops.dq_failures``.

Most rules are **report-only**. A critical rule sets ``enforce: true`` (error rules in silver
or gold only; bronze shows what the source sends and is never enforced): after all results
are logged, the run raises :class:`DQGateFailed` if an enforced rule FAILs. The job runs the
silver rules right after building silver, so a failing enforced rule stops it before gold
is rebuilt and the dashboards keep the last good numbers. The run also fails when checks
cannot run (bad config, missing table, DQX error).
"""

from __future__ import annotations

import re
import traceback
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from platform_common.identifiers import qualified_name, validate_identifier
from platform_common.ops_log import DQ_FAILURES, DQRuleResult, OpsLog, sql_literal
from platform_common.templating import render

CRITICALITIES = frozenset({"error", "warn"})
# The data-quality dimension a rule measures (DAMA's six, plus referential integrity).
# Timeliness is measured from ingestion freshness, so few row rules use it.
DIMENSIONS = {
    "completeness": "Required values are present",
    "uniqueness": "No duplicate records",
    "validity": "Values are in the allowed list, range or format",
    "accuracy": "Values are plausible in the real world",
    "consistency": "Related values agree with each other",
    "integrity": "References point to records that exist",
    "timeliness": "Data arrives and is loaded on time",
}
RESULT_COLUMNS = {"error": "_errors", "warn": "_warnings"}  # DQX defaults
STAGE_PREFIX = "_dq_stage_"
SAMPLE_ROWS = 20
_STRING_LITERAL = re.compile(r"'.*'")


@dataclass(frozen=True)
class DQTable:
    table: str
    layer: str
    checks: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class DQConfig:
    catalog_key: str
    schema_keys: dict[str, str]
    tables: tuple[DQTable, ...]

    @property
    def value_keys(self) -> list[str]:
        return [self.catalog_key, *self.schema_keys.values()]


class DQRunFailed(RuntimeError):
    """At least one table's checks could not run; the other tables were still checked."""


class DQGateFailed(RuntimeError):
    """An enforced (critical) rule failed; its results are logged, the job must stop."""


@dataclass
class DQContext:
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    job_run_id: str | None = None
    project: str = ""


# --------------------------------------------------------------------------- config


def parse_dq_config(data: Mapping[str, Any]) -> DQConfig:
    settings = data.get("settings") or {}
    tables = []
    for raw in data.get("tables") or []:
        unknown = set(raw) - {"table", "layer", "checks"}
        if unknown:
            raise ValueError(f"table {raw.get('table')!r}: unknown keys {sorted(unknown)}")
        tables.append(
            DQTable(
                str(raw.get("table", "")), str(raw.get("layer", "")), tuple(raw.get("checks") or ())
            )
        )
    return DQConfig(
        catalog_key=settings.get("catalog", "catalog"),
        schema_keys=dict(settings.get("schemas") or {}),
        tables=tuple(tables),
    )


def load_dq_config(path: str | Path, values: Mapping[str, str] | None = None) -> DQConfig:
    """Load the rule file; with ``values`` its ``${...}`` placeholders are rendered first."""
    import yaml

    text = Path(path).read_text(encoding="utf-8")
    if values is not None:
        text = render(text, values)
    return parse_dq_config(yaml.safe_load(text) or {})


# keys this module reads and DQX must not see
OWN_KEYS = ("description", "dimension", "enforce")
REPORT_ONLY_LAYERS = frozenset({"bronze"})  # what the source sends: measured, never enforced


def _format_argument(value: Any) -> str:
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_format_argument(v) for v in value) + "]"
    return str(value)


def rule_definition(check: Mapping[str, Any]) -> str:
    """The rule as configured, readable: the SQL of a sql_expression, else function(args)."""
    body = check.get("check") or {}
    arguments = dict(body.get("arguments") or {})
    if body.get("function") == "sql_expression" and "expression" in arguments:
        return str(arguments["expression"])
    args = ", ".join(f"{k}={_format_argument(v)}" for k, v in arguments.items() if k != "msg")
    return f"{body.get('function', '')}({args})"


def dqx_check(check: Mapping[str, Any]) -> dict[str, Any]:
    """The check as DQX expects it (our own keys removed)."""
    return {k: v for k, v in check.items() if k not in OWN_KEYS}


def _rule_columns(check: Mapping[str, Any]) -> list[str]:
    arguments = (check.get("check") or {}).get("arguments") or {}
    if "column" in arguments:
        return [str(arguments["column"])]
    return [str(c) for c in arguments.get("columns") or []]


def validate_dq_config(config: DQConfig) -> list[str]:
    """Structural problems (empty when valid). DQX's own validate_checks runs at run time."""
    problems: list[str] = []
    if not config.tables:
        problems.append("no tables configured")
    seen_tables: set[tuple[str, str]] = set()
    for spec in config.tables:
        label = f"table {spec.table!r}"
        try:
            validate_identifier(spec.table)
        except ValueError as exc:
            problems.append(f"{label}: {exc}")
        if spec.layer not in config.schema_keys:
            problems.append(f"{label}: unknown layer {spec.layer!r}")
        if (spec.layer, spec.table) in seen_tables:
            problems.append(f"{label}: listed twice")
        seen_tables.add((spec.layer, spec.table))
        if not spec.checks:
            problems.append(f"{label}: no checks")
        names: set[str] = set()
        for check in spec.checks:
            name = check.get("name")
            if not name:
                problems.append(f"{label}: every check needs a 'name'")
                continue
            try:
                validate_identifier(name)
            except ValueError as exc:
                problems.append(f"{label} check: {exc}")
            if name in names:
                problems.append(f"{label}: duplicate check name {name!r}")
            names.add(name)
            if check.get("criticality") not in CRITICALITIES:
                problems.append(f"{label} {name}: criticality must be 'error' or 'warn'")
            body = check.get("check") or {}
            if not str(check.get("description") or "").strip():
                problems.append(f"{label} {name}: add a plain-language 'description'")
            enforce = check.get("enforce", False)
            if not isinstance(enforce, bool):
                problems.append(f"{label} {name}: enforce must be true or false")
            elif enforce and check.get("criticality") != "error":
                problems.append(f"{label} {name}: only error rules can be enforced")
            elif enforce and spec.layer in REPORT_ONLY_LAYERS:
                problems.append(f"{label} {name}: {spec.layer} rules are report-only")
            if check.get("dimension") not in DIMENSIONS:
                problems.append(f"{label} {name}: dimension must be one of {', '.join(DIMENSIONS)}")
            if not body.get("function"):
                problems.append(f"{label} {name}: check.function is missing")
            allowed = (body.get("arguments") or {}).get("allowed")
            if body.get("function") == "is_in_list" and allowed is not None:
                bare = [
                    v for v in allowed if isinstance(v, str) and not _STRING_LITERAL.fullmatch(v)
                ]
                if bare:
                    problems.append(
                        f"{label} {name}: is_in_list reads bare strings as columns; "
                        f"quote literals like \"'{bare[0]}'\""
                    )
            # An unquoted comma in a YAML flow mapping (msg: a, b) silently becomes an extra
            # argument with no value; DQX then rejects the whole table at run time.
            empty = [k for k, v in (body.get("arguments") or {}).items() if v is None]
            if empty:
                problems.append(
                    f"{label} {name}: argument {empty[0]!r} has no value "
                    "(quote text that contains a comma)"
                )
    return problems


# --------------------------------------------------------------------------- execution


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _scalar(spark: Any, sql: str) -> Any:
    return spark.sql(sql).collect()[0][0]


def failure_counts_sql(stage: str, column: str) -> str:
    return (
        f"SELECT r.name, COUNT(*) FROM (SELECT explode({column}) AS r FROM {stage}) GROUP BY r.name"
    )


def samples_sql(
    stage: str, column: str, source_columns: Iterable[str], ctx: DQContext, layer: str, table: str
) -> str:
    row = ", ".join(f"`{c}`" for c in source_columns)
    return (
        f"INSERT INTO {{target}} SELECT {sql_literal(ctx.run_id)}, {sql_literal(ctx.project)}, "
        f"{sql_literal(layer)}, {sql_literal(table)}, rule, criticality, message, row_json, "
        "current_timestamp() FROM ("
        f"SELECT r.name AS rule, {sql_literal('error' if column == '_errors' else 'warn')} "
        "AS criticality, r.message AS message, "
        f"to_json(struct({row})) AS row_json, "
        "ROW_NUMBER() OVER (PARTITION BY r.name ORDER BY r.name) AS n "
        f"FROM (SELECT *, explode({column}) AS r FROM {stage})"
        f") WHERE n <= {SAMPLE_ROWS}"
    )


def check_table(
    spark: Any,
    engine: Any,
    config: DQConfig,
    spec: DQTable,
    values: Mapping[str, str],
    ops: OpsLog,
    ctx: DQContext,
    log: Callable[[str], None] = print,
) -> list[DQRuleResult]:
    full = qualified_name(
        values[config.catalog_key], values[config.schema_keys[spec.layer]], spec.table
    )
    stage = ops.table(STAGE_PREFIX + spec.table)
    checks = [dict(c) for c in spec.checks]
    dqx_checks = [dqx_check(c) for c in checks]
    started = _now()

    def result(
        check: Mapping[str, Any],
        checked: int | None,
        failed: int | None,
        status: str,
        error: str | None = None,
    ) -> DQRuleResult:
        return DQRuleResult(
            run_id=ctx.run_id,
            job_run_id=ctx.job_run_id,
            project=ctx.project,
            layer=spec.layer,
            table_name=spec.table,
            rule=str(check["name"]),
            function=str((check.get("check") or {}).get("function", "")),
            criticality=str(check.get("criticality", "")),
            columns=", ".join(_rule_columns(check)) or None,
            rows_checked=checked,
            rows_failed=failed,
            status=status,
            dimension=check.get("dimension"),
            description=check.get("description"),
            definition=rule_definition(check),
            checked_at=started,
            error_message=error,
        )

    try:
        status = engine.validate_checks(dqx_checks)
        if getattr(status, "has_errors", False):
            raise ValueError(f"DQX rejected the checks for {full}: {status}")
        source = spark.table(full.replace("`", ""))
        columns = list(source.columns)
        checked = engine.apply_checks_by_metadata(source, dqx_checks)
        failing = checked.where(" OR ".join(f"{c} IS NOT NULL" for c in RESULT_COLUMNS.values()))
        failing.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(
            stage.replace("`", "")
        )
        rows_checked = int(_scalar(spark, f"SELECT COUNT(*) FROM {full}"))
        failed: dict[str, int] = {}
        for column in RESULT_COLUMNS.values():
            for name, count in spark.sql(failure_counts_sql(stage, column)).collect():
                failed[str(name)] = failed.get(str(name), 0) + int(count)
            spark.sql(
                samples_sql(stage, column, columns, ctx, spec.layer, spec.table).replace(
                    "{target}", ops.table(DQ_FAILURES)
                )
            )
        spark.sql(f"DROP TABLE IF EXISTS {stage}")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}"
        log(f"ERROR {full}: {error}")
        return [result(c, None, None, "ERROR", error) for c in checks]

    results = []
    for check in checks:
        n = failed.get(str(check["name"]), 0)
        status = "PASS" if n == 0 else ("FAIL" if check["criticality"] == "error" else "WARN")
        results.append(result(check, rows_checked, n, status))
    bad = [f"{r.rule}={r.rows_failed}" for r in results if r.status != "PASS"]
    log(
        f"{full}: {len(checks)} rule(s) on {rows_checked} rows; failing: {', '.join(bad) or 'none'}"
    )
    return results


def run_quality(
    spark: Any,
    config_path: str | Path,
    values: Mapping[str, str],
    engine: Any,
    ctx: DQContext,
    ops_schema: str,
    log: Callable[[str], None] = print,
    layers: Iterable[str] | None = None,
) -> list[DQRuleResult]:
    """Validate the rule file, check every table (of ``layers``, default all) and log the
    results; then raise if a check errored or an enforced rule failed."""
    config = load_dq_config(config_path, values)
    problems = validate_dq_config(config)
    if problems:
        raise ValueError("invalid data-quality config:\n  " + "\n  ".join(problems))
    wanted = set(layers) if layers else set(config.schema_keys)
    unknown = wanted - set(config.schema_keys)
    if unknown:
        raise ValueError(f"unknown layer(s) {sorted(unknown)}")
    enforced = {
        (spec.layer, spec.table, check["name"])
        for spec in config.tables
        for check in spec.checks
        if check.get("enforce") is True
    }
    ops = OpsLog(spark, values[config.catalog_key], ops_schema)
    ops.ensure_tables()
    log(f"data-quality run {ctx.run_id}")
    results: list[DQRuleResult] = []
    for spec in (s for s in config.tables if s.layer in wanted):
        table_results = check_table(spark, engine, config, spec, values, ops, ctx, log)
        ops.record_dq_results(table_results)
        results.extend(table_results)
    errored = sorted({r.table_name for r in results if r.status == "ERROR"})
    if errored:
        raise DQRunFailed(f"checks could not run for: {', '.join(errored)}")
    counts = {s: sum(r.status == s for r in results) for s in ("PASS", "WARN", "FAIL")}
    log(f"{len(results)} rule result(s): {counts}")
    gate = sorted(
        f"{r.layer}.{r.table_name}.{r.rule} ({r.rows_failed} rows)"
        for r in results
        if r.status == "FAIL" and (r.layer, r.table_name, r.rule) in enforced
    )
    if gate:
        raise DQGateFailed(f"enforced rule(s) failed, stopping the job: {', '.join(gate)}")
    return results
