"""The tables the forecasting job writes: schemas, comments, tags and a pandas -> Delta writer.

The tables are small (stores x channels x categories x weeks), so the job builds them in pandas and
writes them with plain SQL: ``CREATE TABLE IF NOT EXISTS`` with an explicit schema, then
``DELETE`` of the rows being replaced and an append. Forecast history is kept (one block of
rows per ``as_of_week``); the accuracy table and the weekly series are rebuilt in full.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import pandas as pd
from platform_common.identifiers import qualified_name
from platform_common.tables import column_tag_sql

from forecasting.evaluation import accuracy_columns
from forecasting.scoring import FORECAST_COLUMNS


@dataclass(frozen=True)
class TableDef:
    name: str
    layer: str  # silver | gold
    columns: tuple[tuple[str, str], ...]  # (name, Spark SQL type)
    comment: str
    replace_by: tuple[str, ...] = ()  # delete rows with these key values before appending
    tags: tuple[tuple[str, dict[str, str]], ...] = ()
    after_write: tuple[str, ...] = ()  # SQL run after the append; {target} = the table

    @property
    def column_names(self) -> list[str]:
        return [name for name, _ in self.columns]

    def ddl(self, target: str) -> str:
        cols = ", ".join(f"`{n}` {t}" for n, t in self.columns)
        return f"CREATE TABLE IF NOT EXISTS {target} ({cols})"


_REGION_TAG = (("region", {"row_scope": "region"}),)

SERIES = TableDef(
    name="forecasting_series_week",
    layer="silver",
    columns=(
        ("store_id", "STRING"),
        ("channel", "STRING"),
        ("category", "STRING"),
        ("week_start", "DATE"),
        ("units", "DOUBLE"),
        ("lost_units", "DOUBLE"),
        ("net_sales", "DOUBLE"),
        ("region", "STRING"),
    ),
    comment=(
        "Closed weeks (Monday to Sunday) of demand per store, channel and category, "
        "zero-filled: units = units sold + lost units (stockouts); the input of training "
        "and scoring."
    ),
)

FORECAST = TableDef(
    name="fct_forecasting_week",
    layer="gold",
    columns=tuple(
        (c, t)
        for c, t in (
            ("as_of_week", "DATE"),
            ("store_id", "STRING"),
            ("channel", "STRING"),
            ("category", "STRING"),
            ("region", "STRING"),
            ("target_week", "DATE"),
            ("horizon_weeks", "INT"),
            ("forecast_units", "DOUBLE"),
            ("benchmark_units", "DOUBLE"),
            ("forecast_net_sales", "DOUBLE"),
            ("model_name", "STRING"),
            ("model_version", "STRING"),
            ("forecast_method", "STRING"),
            ("run_date", "DATE"),
            ("run_id", "STRING"),
            ("is_latest_run", "BOOLEAN"),
        )
    ),
    comment=(
        "Weekly demand forecast per store, channel, category and target week, one block per "
        "forecasting run (as_of_week = last closed week known then), with the "
        "seasonal-naive benchmark and the model version."
    ),
    replace_by=("as_of_week",),
    tags=_REGION_TAG,
    # A newer run moves the flag, so dashboards read "the next weeks" without a subquery.
    after_write=(
        "UPDATE {target} SET is_latest_run = (as_of_week = (SELECT MAX(as_of_week) FROM {target}))",
    ),
)

ACCURACY = TableDef(
    name="fct_forecasting_accuracy_week",
    layer="gold",
    columns=(
        ("as_of_week", "DATE"),
        ("store_id", "STRING"),
        ("channel", "STRING"),
        ("category", "STRING"),
        ("region", "STRING"),
        ("target_week", "DATE"),
        ("horizon_weeks", "INT"),
        ("actual_units", "DOUBLE"),
        ("forecast_units", "DOUBLE"),
        ("benchmark_units", "DOUBLE"),
        ("actual_net_sales", "DOUBLE"),
        ("forecast_net_sales", "DOUBLE"),
        ("error", "DOUBLE"),
        ("abs_error", "DOUBLE"),
        ("abs_error_benchmark", "DOUBLE"),
        ("abs_pct_error", "DOUBLE"),
        ("model_version", "STRING"),
        ("forecast_method", "STRING"),
        ("run_date", "DATE"),
        # added last: older tables get them with ALTER TABLE ADD COLUMNS (positional append)
        ("tracking_signal", "DOUBLE"),
        ("is_biased", "BOOLEAN"),
        ("replenished_units", "DOUBLE"),
        ("replenishment_forecast_units", "DOUBLE"),
    ),
    comment=(
        "Forecast against actual per store, channel, category, target week and horizon, "
        "using the forecast issued horizon weeks before (as-of), with absolute "
        "error, the seasonal-naive benchmark error, the tracking signal (cumulative "
        "error over MAD per series and horizon; biased when above 4 in absolute value) and, "
        "on STORE rows, the units the DC shipped to the store for replenishment against the "
        "store forecast."
    ),
    tags=_REGION_TAG,
)

TRAINING_RUNS = TableDef(
    name="forecasting_training_runs",
    layer="silver",
    columns=(
        ("trained_at", "TIMESTAMP"),
        ("job_run_id", "STRING"),
        ("model_name", "STRING"),
        ("model_version", "STRING"),
        ("registry_status", "STRING"),
        ("promoted", "BOOLEAN"),
        ("train_rows", "INT"),
        ("holdout_rows", "INT"),
        ("holdout_wape", "DOUBLE"),
        ("holdout_bias", "DOUBLE"),
        ("holdout_benchmark_wape", "DOUBLE"),
        ("holdout_improvement_vs_benchmark", "DOUBLE"),
    ),
    comment=(
        "One row per training run: holdout accuracy of the model against the "
        "seasonal-naive benchmark, registry outcome and whether the model became "
        "champion."
    ),
)

ALL_TABLES = (SERIES, FORECAST, ACCURACY, TRAINING_RUNS)

assert [c for c, _ in FORECAST.columns] == FORECAST_COLUMNS
assert [c for c, _ in ACCURACY.columns] == accuracy_columns()


def _python(value: Any) -> Any:
    """A pandas / numpy value as a plain Python value Spark accepts (NaN and NaT -> None)."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if hasattr(value, "item"):
        return _python(value.item())
    return value


def rows_for(table: TableDef, frame: pd.DataFrame) -> list[tuple]:
    """The frame's rows in the table's column order, dates as ``date`` for DATE columns."""
    types = dict(table.columns)
    rows = []
    for record in frame[table.column_names].itertuples(index=False, name=None):
        row = []
        for name, value in zip(table.column_names, record, strict=True):
            value = _python(value)
            if types[name] == "DATE" and isinstance(value, datetime):
                value = value.date()
            elif types[name] == "INT" and value is not None:
                value = int(value)
            row.append(value)
        rows.append(tuple(row))
    return rows


def target_name(table: TableDef, catalog: str, schemas: dict[str, str]) -> str:
    return qualified_name(catalog, schemas[table.layer], table.name)


def write_table(
    spark: Any,
    table: TableDef,
    frame: pd.DataFrame,
    catalog: str,
    schemas: dict[str, str],
    log: Callable[[str], None] = print,
    full_replace: bool = False,
) -> int:
    """Write ``frame`` to the table; returns the rows written.

    ``full_replace`` empties the table first; otherwise rows with the same ``replace_by`` key
    values as the frame are deleted (re-running a week replaces that week), and tables
    without such a key are appended to.
    """
    target = target_name(table, catalog, schemas)
    spark.sql(table.ddl(target))
    _add_missing_columns(spark, table, target)
    if full_replace:
        spark.sql(f"DELETE FROM {target}")
    elif table.replace_by and not frame.empty:
        keys = frame[list(table.replace_by)].drop_duplicates()
        for record in keys.itertuples(index=False, name=None):
            condition = " AND ".join(
                f"`{k}` = {_literal(_python(v))}"
                for k, v in zip(table.replace_by, record, strict=True)
            )
            spark.sql(f"DELETE FROM {target} WHERE {condition}")
    if not frame.empty:
        schema = ", ".join(f"{n} {t}" for n, t in table.columns)
        spark.createDataFrame(rows_for(table, frame), schema).write.mode("append").saveAsTable(
            target.replace("`", "")
        )
    for statement in table.after_write:
        spark.sql(statement.format(target=target))
    spark.sql(f"COMMENT ON TABLE {target} IS '{table.comment}'")
    for column, tags in table.tags:
        spark.sql(column_tag_sql(target, column, tags))
    log(f"{target}: {len(frame)} row(s) written")
    return len(frame)


def _add_missing_columns(spark: Any, table: TableDef, target: str) -> None:
    """Add columns the table definition has gained since the table was created."""
    existing = getattr(spark.sql(f"SELECT * FROM {target} LIMIT 0"), "columns", None)
    if existing is None:
        return
    have = {c.lower() for c in existing}
    missing = [(n, t) for n, t in table.columns if n.lower() not in have]
    if missing:
        cols = ", ".join(f"`{n}` {t}" for n, t in missing)
        spark.sql(f"ALTER TABLE {target} ADD COLUMNS ({cols})")


def _literal(value: Any) -> str:
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return f"DATE'{value.isoformat()}'"
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return str(value)
