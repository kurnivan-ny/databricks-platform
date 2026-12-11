import re
import textwrap
from pathlib import Path

import pytest
from platform_common.dq import (
    DIMENSIONS,
    DQContext,
    DQGateFailed,
    DQRunFailed,
    load_dq_config,
    parse_dq_config,
    run_quality,
    validate_dq_config,
)

VALUES = {"catalog": "dev", "bronze_schema": "bronze", "silver_schema": "silver"}
CONFIG = textwrap.dedent(
    """
    settings:
      catalog: catalog
      schemas: {bronze: bronze_schema, silver: silver_schema}
    tables:
      - table: txns
        layer: bronze
        checks:
          - name: store_id_present
            description: Every receipt has a store
            dimension: completeness
            criticality: error
            check: {function: is_not_null, arguments: {column: store_id}}
          - name: store_exists
            description: The store exists
            dimension: integrity
            criticality: error
            check:
              function: foreign_key
              arguments: {columns: [store_id], ref_columns: [store_id],
                          ref_table: "${catalog}.${bronze_schema}.stores"}
          - name: big_basket
            description: Baskets stay small
            dimension: accuracy
            criticality: warn
            check: {function: sql_expression, arguments: {expression: qty < 50}}
      - table: lines
        layer: silver
        checks:
          - name: line_unique
            description: One row per line
            dimension: uniqueness
            criticality: error
            enforce: true
            check: {function: is_unique, arguments: {columns: [txn_id, line_no]}}
    """
)


class Status:
    def __init__(self, has_errors=False):
        self.has_errors = has_errors

    def __str__(self):
        return "bad check" if self.has_errors else "No errors found"


class FakeEngine:
    def __init__(self, invalid=False):
        self.invalid = invalid
        self.applied = []

    def validate_checks(self, checks):
        return Status(self.invalid)

    def apply_checks_by_metadata(self, df, checks):
        self.applied.append((df.name, checks))
        return df


class _Frame:
    def __init__(self, spark, name):
        self.spark, self.name = spark, name
        self.columns = ["txn_id", "store_id", "qty"]
        self.write = self

    def where(self, condition):
        self.spark.conditions.append(condition)
        return self

    def mode(self, _):
        return self

    def option(self, *_):
        return self

    def saveAsTable(self, name):
        self.spark.stages[name] = self.name


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def collect(self):
        return self.rows


class FakeSpark:
    """Answers the counting queries of platform_common.dq from a scenario."""

    def __init__(self, rows=100, failures=None, missing=()):
        self.rows = rows
        self.failures = failures or {}  # (table, column) -> [(rule, count)]
        self.missing = set(missing)
        self.statements, self.conditions = [], []
        self.stages = {}

    def table(self, name):
        table = name.split(".")[-1]
        if table in self.missing:
            raise LookupError(f"TABLE_OR_VIEW_NOT_FOUND {name}")
        return _Frame(self, table)

    def sql(self, statement):
        self.statements.append(statement)
        if statement.startswith("SELECT COUNT(*)"):
            return _Result([(self.rows,)])
        match = re.search(
            r"explode\((_errors|_warnings)\) AS r FROM `dev`\.`ops`\.`_dq_stage_(\w+)`\) GROUP",
            statement,
        )
        if match:
            column, table = match.groups()
            return _Result(self.failures.get((table, column), []))
        return _Result([])

    def executed(self, prefix):
        return [s for s in self.statements if s.startswith(prefix)]


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "dq_checks.yml"
    path.write_text(CONFIG, encoding="utf-8")
    return path


def run(spark, engine, config_path):
    ctx = DQContext(run_id="r1", job_run_id="7", project="sales")
    return run_quality(spark, config_path, VALUES, engine, ctx, "ops", log=lambda _: None)


def inserted(spark, table):
    return spark.executed(f"INSERT INTO `dev`.`ops`.`{table}`")


# ------------------------------------------------------------------ config


@pytest.mark.parametrize(
    "path",
    sorted((Path(__file__).resolve().parents[2] / "projects").glob("*/src/quality/dq_checks.yml")),
    ids=lambda p: p.parts[-4],
)
def test_every_project_rule_file_is_valid(path):
    values = {
        "catalog": "dev",
        "bronze_schema": "b",
        "silver_schema": "s",
        "gold_schema": "g",
        "semantic_schema": "m",
    }
    assert validate_dq_config(load_dq_config(path, values)) == []


def test_unquoted_comma_in_a_message_is_reported(tmp_path):
    path = tmp_path / "dq.yml"
    path.write_text(
        textwrap.dedent(
            """
            tables:
              - table: t
                layer: gold
                checks:
                  - name: r
                    description: d
                    dimension: validity
                    criticality: error
                    check: {function: sql_expression, arguments: {expression: x > 0, msg: a, b}}
            """
        ),
        encoding="utf-8",
    )
    values = {"catalog": "dev", "bronze_schema": "b", "silver_schema": "s", "gold_schema": "g"}
    problems = validate_dq_config(load_dq_config(path, values))
    assert any("has no value" in p for p in problems)


def test_repo_rule_file_is_valid():
    path = Path(__file__).resolve().parents[2] / "projects/sales/src/quality/dq_checks.yml"
    values = {"catalog": "dev", "bronze_schema": "b", "silver_schema": "s", "gold_schema": "g"}
    config = load_dq_config(path, values)
    assert validate_dq_config(config) == []
    assert {t.layer for t in config.tables} == {"bronze", "silver", "gold"}
    used = {c["dimension"] for t in config.tables for c in t.checks}
    assert used == set(DIMENSIONS) - {"timeliness"}  # timeliness = ingestion freshness
    ref_tables = [
        c["check"]["arguments"]["ref_table"]
        for t in config.tables
        for c in t.checks
        if c["check"]["function"] == "foreign_key"
    ]
    assert ref_tables and all(r.startswith("dev.") for r in ref_tables)


@pytest.mark.parametrize(
    ("check", "problem"),
    [
        ({"criticality": "error", "check": {"function": "is_not_null"}}, "needs a 'name'"),
        ({"name": "x", "criticality": "warn", "check": {"function": "f"}}, "description"),
        (
            {"name": "x", "description": "d", "criticality": "warn", "check": {"function": "f"}},
            "dimension",
        ),
        (
            {
                "name": "x",
                "description": "d",
                "dimension": "speed",
                "criticality": "warn",
                "check": {"function": "f"},
            },
            "dimension must be one of",
        ),
        ({"name": "x", "criticality": "fatal", "check": {"function": "f"}}, "criticality"),
        ({"name": "x", "criticality": "warn", "check": {}}, "check.function"),
        (
            {
                "name": "x",
                "criticality": "warn",
                "check": {
                    "function": "is_in_list",
                    "arguments": {"column": "c", "allowed": ["SALE"]},
                },
            },
            "quote literals",
        ),
    ],
)
def test_invalid_checks_are_reported(check, problem):
    config = parse_dq_config(
        {
            "settings": {"schemas": {"bronze": "b"}},
            "tables": [{"table": "t", "layer": "bronze", "checks": [check]}],
        }
    )
    assert any(problem in p for p in validate_dq_config(config))


def test_duplicate_rule_names_and_unknown_layer_are_reported():
    check = {"name": "x", "description": "d", "criticality": "warn", "check": {"function": "f"}}
    config = parse_dq_config(
        {
            "settings": {"schemas": {"bronze": "b"}},
            "tables": [{"table": "t", "layer": "gold", "checks": [check, check]}],
        }
    )
    problems = validate_dq_config(config)
    assert any("unknown layer" in p for p in problems)
    assert any("duplicate check name" in p for p in problems)


def test_placeholders_are_rendered_and_unknown_ones_rejected(config_path):
    config = load_dq_config(config_path, VALUES)
    fk = config.tables[0].checks[1]["check"]["arguments"]
    assert fk["ref_table"] == "dev.bronze.stores"
    with pytest.raises(KeyError):
        load_dq_config(config_path, {"catalog": "dev"})


# ------------------------------------------------------------------ execution


def test_results_per_rule_with_status_from_criticality(config_path):
    spark = FakeSpark(
        rows=100,
        failures={
            ("txns", "_errors"): [("store_id_present", 3)],
            ("txns", "_warnings"): [("big_basket", 2)],
        },
    )
    engine = FakeEngine()
    results = run(spark, engine, config_path)

    status = {(r.table_name, r.rule): (r.status, r.rows_failed, r.rows_checked) for r in results}
    assert status == {
        ("txns", "store_id_present"): ("FAIL", 3, 100),
        ("txns", "store_exists"): ("PASS", 0, 100),
        ("txns", "big_basket"): ("WARN", 2, 100),
        ("lines", "line_unique"): ("PASS", 0, 100),
    }
    # checks reach DQX with placeholders rendered, tables read from their layer's schema
    assert [name for name, _ in engine.applied] == ["txns", "lines"]
    assert engine.applied[0][1][1]["check"]["arguments"]["ref_table"] == "dev.bronze.stores"
    # only failing rows are staged; samples kept; stage dropped
    assert spark.conditions[0] == "_errors IS NOT NULL OR _warnings IS NOT NULL"
    samples = inserted(spark, "dq_failures")
    assert len(samples) == 4 and all("n <= 20" in s for s in samples)
    assert "to_json(struct(`txn_id`, `store_id`, `qty`))" in samples[0]
    assert len(spark.executed("DROP TABLE IF EXISTS `dev`.`ops`.`_dq_stage_")) == 2
    rows = inserted(spark, "dq_results")
    assert len(rows) == 2 and "'FAIL'" in rows[0] and "'7'" in rows[0]


def test_failing_report_only_rules_do_not_fail_the_run(config_path):
    spark = FakeSpark(failures={("txns", "_errors"): [("store_id_present", 10)]})
    results = run(spark, FakeEngine(), config_path)  # no exception: not enforced
    assert [r.status for r in results if r.rule == "store_id_present"] == ["FAIL"]


def test_failing_enforced_rule_is_logged_then_stops_the_run(config_path):
    spark = FakeSpark(failures={("lines", "_errors"): [("line_unique", 10)]})
    with pytest.raises(DQGateFailed, match=r"silver\.lines\.line_unique \(10 rows\)"):
        run(spark, FakeEngine(), config_path)
    assert len(inserted(spark, "dq_results")) == 2  # both tables logged before stopping


def test_layers_select_the_tables_checked(config_path):
    ctx = DQContext(run_id="r1", project="sales")
    spark, engine = FakeSpark(), FakeEngine()
    run_quality(
        spark, config_path, VALUES, engine, ctx, "ops", log=lambda _: None, layers=["silver"]
    )
    assert [name for name, _ in engine.applied] == ["lines"]
    with pytest.raises(ValueError, match="unknown layer"):
        run_quality(spark, config_path, VALUES, engine, ctx, "ops", layers=["platinum"])


@pytest.mark.parametrize(
    ("layer", "criticality", "enforce", "problem"),
    [
        ("silver", "warn", True, "only error rules can be enforced"),
        ("bronze", "error", True, "report-only"),
        ("silver", "error", "yes", "true or false"),
    ],
)
def test_enforce_is_validated(layer, criticality, enforce, problem):
    check = {
        "name": "x",
        "description": "d",
        "dimension": "validity",
        "criticality": criticality,
        "enforce": enforce,
        "check": {"function": "f"},
    }
    config = parse_dq_config(
        {
            "settings": {"schemas": {"bronze": "b", "silver": "s"}},
            "tables": [{"table": "t", "layer": layer, "checks": [check]}],
        }
    )
    assert any(problem in p for p in validate_dq_config(config))


def test_a_table_that_cannot_be_checked_is_logged_then_raised(config_path):
    spark = FakeSpark(missing={"txns"})
    with pytest.raises(DQRunFailed, match="txns"):
        run(spark, FakeEngine(), config_path)
    rows = inserted(spark, "dq_results")
    assert "'ERROR'" in rows[0] and "TABLE_OR_VIEW_NOT_FOUND" in rows[0]
    assert "'PASS'" in rows[1]  # the other table was still checked


def test_checks_rejected_by_dqx_are_an_error(config_path):
    with pytest.raises(DQRunFailed):
        run(FakeSpark(), FakeEngine(invalid=True), config_path)


def test_description_and_dimension_are_logged_but_not_sent_to_dqx(config_path):
    spark, engine = FakeSpark(), FakeEngine()
    results = run(spark, engine, config_path)
    sent = [c for _, checks in engine.applied for c in checks]
    assert all(not {"description", "dimension", "enforce"} & set(c) for c in sent)
    by_rule = {r.rule: r for r in results}
    assert by_rule["store_id_present"].description == "Every receipt has a store"
    assert by_rule["store_id_present"].dimension == "completeness"
    assert by_rule["store_exists"].dimension == "integrity"
    assert by_rule["store_id_present"].definition == "is_not_null(column=store_id)"
    assert by_rule["big_basket"].definition == "qty < 50"
    assert by_rule["store_exists"].definition == (
        "foreign_key(columns=[store_id], ref_columns=[store_id], ref_table=dev.bronze.stores)"
    )
    assert by_rule["line_unique"].definition == "is_unique(columns=[txn_id, line_no])"
