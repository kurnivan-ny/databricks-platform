import re
import textwrap
from pathlib import Path

import pytest
from platform_common.ingestion import (
    IngestionFailed,
    RunContext,
    SourceConfig,
    SourceTable,
    detect_schema_changes,
    ingest_sources,
    jdbc_url,
    load_sources,
    merge_sql,
    parse_sources,
    snapshot_sources,
    source_query,
    validate_sources,
)
from platform_common.ops_log import sql_literal

VALUES = {"catalog": "dev", "bronze_schema": "bronze", "ops_schema": "ops"}
AUDIT = [("_ingested_at", "timestamp"), ("_run_id", "string"), ("_source", "string")]
STORES = [("store_id", "string"), ("store_name", "string"), ("is_deleted", "boolean")]
TXNS = [("txn_id", "string"), ("created_at", "timestamp")]
PRODUCTS = [("product_id", "string"), ("unit_price", "decimal(12,2)"), ("updated_at", "timestamp")]

CONFIG = textwrap.dedent(
    """
    source: {system: neon_pos, schema: pos, watermark_lag_minutes: 10}
    target: {catalog: catalog, schema: bronze_schema, ops_schema: ops_schema}
    tables:
      - {source: stores, target: pos_stores, load: overwrite}
      - {source: products, target: pos_products, load: update, keys: [product_id],
         watermark: updated_at}
      - {source: transactions, target: pos_transactions, load: append, keys: [txn_id],
         watermark: created_at, comment: Receipt headers.}
    """
)


class Row(tuple):
    def __new__(cls, metrics):
        obj = super().__new__(cls, metrics.values())
        obj.metrics = metrics
        return obj

    def asDict(self):
        return dict(self.metrics)


class FakeIngestSpark:
    """Scenario-driven stand-in: knows row counts, max watermarks and column types of the
    source tables and records every SQL statement; it does not execute SQL."""

    def __init__(self, source, targets=(), watermarks=None, fail_on=()):
        self.source = source  # table -> {"rows": n, "max": str|None, "dtypes": [...]}
        self.tables = {f"dev.bronze.{t}": dt for t, dt in dict(targets).items()}
        self.watermarks = dict(watermarks or {})
        self.fail_on = set(fail_on)
        self.statements: list[str] = []
        self.queries: list[str] = []
        self.stages: dict[str, str] = {}  # stage table -> source table
        self.conf = self
        self.catalog = self
        self.settings: dict[str, str] = {}

    # spark.conf / spark.catalog
    def set(self, key, value):
        self.settings[key] = value

    def tableExists(self, name):
        return name in self.tables

    # reader + DataFrame
    def read_jdbc(self, query):
        self.queries.append(query)
        table = re.search(r"FROM pos\.(\w+)", query).group(1)
        if table in self.fail_on:
            raise ConnectionError(f"cannot read {table}")
        return _Frame(self, table)

    def table(self, name):
        return _Table(self.tables[name])

    def sql(self, statement):
        self.statements.append(statement)
        stage = next((s for s in self.stages if f"`{s.split('.')[-1]}`" in statement), None)
        if statement.startswith("SELECT COUNT(*)") and stage:
            return _Result([(self.source[self.stages[stage]]["rows"],)])
        if statement.startswith("SELECT date_format(MAX") and stage:
            return _Result([(self.source[self.stages[stage]]["max"],)])
        if statement.startswith("SELECT watermark_value"):
            table = re.search(r"source_table = '(\w+)'", statement).group(1)
            value = self.watermarks.get(table)
            return _Result([(value,)] if value else [])
        if statement.startswith("CREATE OR REPLACE TABLE") and stage:
            target = statement.split()[4].replace("`", "")
            self.tables[target] = self.tables[stage]
        if statement.startswith("MERGE INTO `dev`.`bronze`") and stage:
            rows = self.source[self.stages[stage]]["rows"]
            return _Result([Row({"num_inserted_rows": rows, "num_updated_rows": 0})])
        return _Result([])

    def executed(self, prefix):
        return [s for s in self.statements if s.startswith(prefix)]


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def collect(self):
        return self.rows


class _Table:
    def __init__(self, dtypes):
        self.dtypes = dtypes


class _Frame:
    def __init__(self, spark, table):
        self.spark, self.source_table = spark, table
        self.write = self

    def selectExpr(self, *exprs):
        self.exprs = exprs
        return self

    def mode(self, _):
        return self

    def option(self, *_):
        return self

    def saveAsTable(self, name):
        self.spark.stages[name] = self.source_table
        self.spark.tables[name] = self.spark.source[self.source_table]["dtypes"] + AUDIT


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "sources.yml"
    path.write_text(CONFIG, encoding="utf-8")
    return path


def source(rows=5, latest="2026-12-03 09:00:00.123456"):
    return {
        "stores": {"rows": 6, "max": None, "dtypes": STORES},
        "products": {"rows": rows, "max": latest, "dtypes": PRODUCTS},
        "transactions": {"rows": rows, "max": latest, "dtypes": TXNS},
    }


def run(spark, config_path, **kwargs):
    ctx = RunContext(run_id="r1", job_run_id="42", project="sales", **kwargs)
    return ingest_sources(spark, config_path, VALUES, spark.read_jdbc, ctx, log=lambda _: None)


def inserts(spark, table):
    return [s for s in spark.executed(f"INSERT INTO `dev`.`ops`.`{table}`")]


# ------------------------------------------------------------------ config


def test_repo_configs_are_valid():
    repo_root = Path(__file__).resolve().parents[2]
    paths = sorted(repo_root.glob("projects/*/src/ingestion/sources.yml"))
    assert paths
    loads = set()
    for path in paths:
        config = load_sources(path)
        assert validate_sources(config) == [], path
        loads |= {t.load for t in config.tables}
    assert {"append", "update"} <= loads <= {"append", "update", "overwrite"}


@pytest.mark.parametrize(
    ("table", "problem"),
    [
        ({"source": "t", "target": "x", "load": "merge"}, "unknown load"),
        ({"source": "t", "target": "x", "load": "update", "watermark": "u"}, "needs 'keys'"),
        ({"source": "t", "target": "x", "load": "append"}, "needs a 'watermark'"),
        ({"source": "t", "target": "x", "load": "overwrite", "watermark": "u"}, "drop 'watermark'"),
        ({"source": "t;drop", "target": "x", "load": "overwrite"}, "Invalid identifier"),
        ({"source": "t", "target": "x", "load": "overwrite", "comment": "it's"}, "quotes"),
    ],
)
def test_invalid_tables_are_reported(table, problem):
    config = parse_sources({"source": {"system": "s", "schema": "pos"}, "tables": [table]})
    assert any(problem in p for p in validate_sources(config))


def test_unknown_table_keys_are_rejected():
    with pytest.raises(ValueError, match="unknown keys"):
        parse_sources({"tables": [{"source": "t", "target": "x", "load": "append", "pk": 1}]})


# ------------------------------------------------------------------ SQL text


def test_source_query_reads_after_watermark_and_before_the_lag():
    config = SourceConfig("neon", "pos", (), watermark_lag_minutes=10)
    spec = SourceTable("products", "p", "update", ("product_id",), "updated_at")
    assert source_query(config, spec, None) == (
        "SELECT * FROM pos.products WHERE updated_at <= now() - make_interval(mins => 10)"
    )
    assert source_query(config, spec, "2026-12-03 09:00:00.5").startswith(
        "SELECT * FROM pos.products WHERE updated_at > TIMESTAMPTZ '2026-12-03 09:00:00.5+00' AND"
    )
    with pytest.raises(ValueError, match="invalid watermark"):
        source_query(config, spec, "2026-12-03' OR 1=1 --")


def test_a_table_can_read_from_another_source_schema():
    """store_ops reads hr.* and pos.cash_counts in one source file: `schema` on a table wins."""
    config = parse_sources(
        {
            "source": {"system": "neon", "schema": "hr"},
            "tables": [
                {"source": "a", "target": "ta", "load": "overwrite"},
                {"source": "b", "target": "tb", "load": "overwrite", "schema": "pos"},
            ],
        }
    )
    assert validate_sources(config) == []
    assert [source_query(config, t, None) for t in config.tables] == [
        "SELECT * FROM hr.a",
        "SELECT * FROM pos.b",
    ]
    bad = parse_sources(
        {
            "source": {"system": "neon", "schema": "hr"},
            "tables": [{"source": "b", "target": "tb", "load": "overwrite", "schema": "x;y"}],
        }
    )
    assert any("schema" in p for p in validate_sources(bad))


def test_overwrite_reads_the_whole_table():
    config = SourceConfig("neon", "pos", ())
    assert source_query(config, SourceTable("stores", "s", "overwrite"), "x") == (
        "SELECT * FROM pos.stores"
    )


def test_merge_sql_uses_explicit_columns():
    sql = merge_sql("t", "s", ["id", "a", "_run_id"], ["id"], update=True)
    assert "ON t.`id` <=> s.`id`" in sql
    assert "UPDATE SET t.`a` = s.`a`, t.`_run_id` = s.`_run_id`" in sql
    assert "INSERT (`id`, `a`, `_run_id`) VALUES (s.`id`, s.`a`, s.`_run_id`)" in sql
    assert "UPDATE" not in merge_sql("t", "s", ["id"], ["id"], update=False)


def test_detect_schema_changes():
    changes = detect_schema_changes(
        [("id", "string"), ("price", "decimal(12,2)"), ("new_col", "int")],
        [("id", "string"), ("price", "double"), ("gone", "string")],
    )
    assert changes == [
        ("TYPE_CHANGED", "price", "double", "decimal(12,2)"),
        ("ADDED", "new_col", None, "int"),
        ("REMOVED", "gone", "string", None),
    ]


def test_jdbc_url_and_literals():
    assert jdbc_url("postgresql", "h:5432", "db", {"sslmode": "require"}) == (
        "jdbc:postgresql://h:5432/db?sslmode=require"
    )
    assert sql_literal("it's \\ fine") == "'it\\'s \\\\ fine'"
    assert sql_literal(None) == "NULL"


# ------------------------------------------------------------------ execution


def test_first_run_creates_targets_logs_runs_and_sets_watermarks(config_path):
    spark = FakeIngestSpark(source())
    results = run(spark, config_path)

    assert [r.status for r in results] == ["SUCCESS"] * 3
    assert spark.settings["spark.sql.session.timeZone"] == "UTC"
    assert spark.executed("CREATE SCHEMA IF NOT EXISTS `dev`.`ops`")
    created = [s.split()[4] for s in spark.executed("CREATE OR REPLACE TABLE")]
    assert created == [f"`dev`.`bronze`.`pos_{t}`" for t in ("stores", "products", "transactions")]
    # watermark only for incremental tables, advanced to the max loaded value
    merges = spark.executed("MERGE INTO `dev`.`ops`.`ingestion_watermarks`")
    assert len(merges) == 2
    assert all("'2026-12-03 09:00:00.123456' AS watermark_value" in m for m in merges)
    runs = inserts(spark, "ingestion_runs")
    assert len(runs) == 3 and all("'SUCCESS'" in r and "'42'" in r for r in runs)
    assert spark.executed("COMMENT ON TABLE `dev`.`bronze`.`pos_transactions`")
    # stage tables are dropped after a successful load
    assert len(spark.executed("DROP TABLE IF EXISTS `dev`.`ops`.`_ingest_stage_")) == 3


def test_audit_columns_are_added(config_path):
    spark = FakeIngestSpark(source())
    frames = []
    original = spark.read_jdbc
    spark.read_jdbc = lambda q: frames.append(original(q)) or frames[-1]
    run(spark, config_path)
    exprs = frames[0].exprs
    assert exprs[0] == "*" and "AS _ingested_at" in exprs[1]
    assert exprs[2] == "'r1' AS _run_id" and exprs[3] == "'neon_pos:pos.stores' AS _source"


def test_incremental_run_merges_from_the_stored_watermark(config_path):
    targets = {
        "pos_stores": STORES + AUDIT,
        "pos_products": PRODUCTS + AUDIT,
        "pos_transactions": TXNS + AUDIT,
    }
    wm = "2026-12-01 00:00:00.000001"
    spark = FakeIngestSpark(source(), targets, {"products": wm, "transactions": wm})
    results = run(spark, config_path)

    assert f"updated_at > TIMESTAMPTZ '{wm}+00'" in spark.queries[1]
    assert f"created_at > TIMESTAMPTZ '{wm}+00'" in spark.queries[2]
    merges = spark.executed("MERGE INTO `dev`.`bronze`")
    assert "WHEN MATCHED THEN UPDATE" in merges[0]  # update
    assert "WHEN MATCHED" not in merges[1]  # append: insert-only, re-runs never duplicate
    assert results[1].watermark_from == wm
    assert results[1].watermark_to == "2026-12-03 09:00:00.123456"
    assert results[2].rows_inserted == 5


def test_full_refresh_ignores_watermarks(config_path):
    spark = FakeIngestSpark(source(), {}, {"products": "2026-12-01 00:00:00"})
    run(spark, config_path, full_refresh=True)
    assert all("> TIMESTAMPTZ" not in q for q in spark.queries)


def test_full_refresh_replaces_existing_targets_instead_of_merging(config_path):
    targets = {"pos_products": PRODUCTS + AUDIT, "pos_transactions": TXNS + AUDIT}
    spark = FakeIngestSpark(source(), targets, {"products": "2026-12-01 00:00:00"})
    run(spark, config_path, full_refresh=True)
    assert spark.executed("CREATE OR REPLACE TABLE `dev`.`bronze`.`pos_products`")
    assert not spark.executed("MERGE INTO `dev`.`bronze`")


def test_no_new_rows_keeps_the_watermark(config_path):
    targets = {"pos_products": PRODUCTS + AUDIT, "pos_transactions": TXNS + AUDIT}
    wm = "2026-12-01 00:00:00"
    spark = FakeIngestSpark(source(rows=0, latest=None), targets, {"products": wm})
    results = run(spark, config_path)
    assert results[1].rows_read == 0 and results[1].watermark_to == wm
    assert not spark.executed("MERGE INTO `dev`.`bronze`")
    assert not spark.executed("MERGE INTO `dev`.`ops`.`ingestion_watermarks`")


def test_new_source_column_is_added_and_logged(config_path):
    targets = {"pos_products": [c for c in PRODUCTS if c[0] != "unit_price"] + AUDIT}
    spark = FakeIngestSpark(source(), targets)
    run(spark, config_path)
    assert spark.executed(
        "ALTER TABLE `dev`.`bronze`.`pos_products` ADD COLUMNS (`unit_price` decimal(12,2))"
    )
    (change,) = inserts(spark, "schema_changes")
    assert "'ADDED'" in change and "'unit_price'" in change


def test_type_change_fails_only_that_table(config_path):
    retyped = [("product_id", "string"), ("unit_price", "double"), ("updated_at", "timestamp")]
    spark = FakeIngestSpark(source(), {"pos_products": retyped + AUDIT})
    with pytest.raises(IngestionFailed, match="1 of 3 table"):
        run(spark, config_path)
    runs = inserts(spark, "ingestion_runs")
    assert ["'FAILED'" in r for r in runs] == [False, True, False]
    assert "SchemaDriftError" in runs[1]
    watermarks = spark.executed("MERGE INTO `dev`.`ops`.`ingestion_watermarks`")
    assert not [m for m in watermarks if "'products' AS source_table" in m]
    (change,) = inserts(spark, "schema_changes")
    assert "'TYPE_CHANGED'" in change and "FAILED" in change


def test_source_failure_is_logged_and_raised_after_other_tables(config_path):
    spark = FakeIngestSpark(source(), fail_on={"stores"})
    with pytest.raises(IngestionFailed, match="stores"):
        run(spark, config_path)
    runs = inserts(spark, "ingestion_runs")
    assert "ConnectionError: cannot read stores" in runs[0]
    assert len(runs) == 3 and "'SUCCESS'" in runs[2]


def test_selected_tables_only(config_path):
    spark = FakeIngestSpark(source())
    ctx = RunContext(run_id="r1")
    results = ingest_sources(
        spark, config_path, VALUES, spark.read_jdbc, ctx, tables=["stores"], log=lambda _: None
    )
    assert [r.source_table for r in results] == ["stores"]
    with pytest.raises(ValueError, match="unknown source table"):
        ingest_sources(spark, config_path, VALUES, spark.read_jdbc, ctx, tables=["nope"])


def test_each_run_registers_how_tables_load(config_path):
    spark = FakeIngestSpark(source())
    run(spark, config_path)
    (merge,) = spark.executed("MERGE INTO `dev`.`ops`.`ingestion_sources`")
    assert "'products' AS source_table" in merge and "'product_id' AS merge_keys" in merge
    assert "'updated_at' AS watermark_column" in merge and "10 AS watermark_lag_minutes" in merge
    stores = (
        "'stores' AS source_table, 'pos_stores' AS target_table, 'overwrite' AS load_type, "
        "NULL AS merge_keys, NULL AS watermark_column, NULL AS watermark_lag_minutes"
    )
    assert stores in merge


def test_dev_first_build_clones_from_the_share_and_reads_missing_ones_from_the_source(config_path):
    from fakes import FakeSpark

    spark = FakeSpark(existing={"prod_share.bronze.pos_stores"})
    copied, missing = snapshot_sources(spark, config_path, VALUES, "prod_share", log=lambda _: None)
    assert copied == ["`dev`.`bronze`.`pos_stores`"]
    assert missing == ["products", "transactions"]  # not in the share yet -> Neon
    assert len(spark.statements) == 1
    assert "DEEP CLONE `prod_share`.`bronze`.`pos_stores`" in spark.statements[0]


def test_dev_snapshot_clones_are_logged_as_ingestion_runs(config_path):
    from fakes import FakeSpark

    spark = FakeSpark(existing={"prod_share.bronze.pos_stores"}, default_count=9)
    ctx = RunContext(job_run_id="42", project="sales")
    snapshot_sources(spark, config_path, VALUES, "prod_share", log=lambda _: None, ctx=ctx)
    (insert,) = spark.executed("INSERT INTO `dev`.`ops`.`ingestion_runs`")
    assert "'snapshot'" in insert and "'prod_share'" in insert and "'SUCCESS'" in insert
    assert "'stores'" in insert and ", 9, 9, 0," in insert


def test_dev_bronze_is_frozen_on_normal_runs_and_reclones_on_refresh(config_path):
    from fakes import FakeSpark

    names = [t.target for t in load_sources(config_path).tables]
    share = {f"prod_share.bronze.{n}" for n in names[:2]}  # the last table is not shared yet
    dev = {f"dev.bronze.{n}" for n in names}
    spark = FakeSpark(existing=share | dev)
    copied, missing = snapshot_sources(spark, config_path, VALUES, "prod_share", log=lambda _: None)
    assert copied == [] and missing == [] and spark.statements == []

    copied, missing = snapshot_sources(
        spark, config_path, VALUES, "prod_share", refresh=True, log=lambda _: None
    )
    assert len(copied) == 2 and missing == ["transactions"]
    assert all("DEEP CLONE `prod_share`.`bronze`." in s for s in spark.statements)
    with pytest.raises(ValueError, match="itself"):
        snapshot_sources(spark, config_path, VALUES, "dev")
