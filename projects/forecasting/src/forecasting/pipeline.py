"""The job's steps: Spark in, pandas inside, Delta out.

    build-features  gold.fct_sales_product_day + fct_inventory_loss_day
                    -> silver.forecasting_series_week (closed weeks)
    train           series -> features -> train if due -> register in Unity Catalog (MLflow)
    score           champion (or the seasonal-naive benchmark) -> gold.fct_forecasting_week
    evaluate        forecasts vs actuals -> gold.fct_forecasting_accuracy_week
    quality-checks  reconciliation and sanity checks (``build_checks``)

The functions take the Spark session and the registry module as arguments so the logic around
them (decisions, SQL) is testable; the heavy lifting is in the pure modules next to this one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from platform_common.identifiers import qualified_name
from platform_common.quality import Check, expect_positive, expect_zero

from forecasting import evaluation, features, model, registry, scoring, tables

REPLENISHMENT_FACT = "fct_scm_replenishment_week"
SALES_FACT = "fct_sales_product_day"
LOSS_FACT = "fct_inventory_loss_day"
PRODUCT_DIM = "dim_product"


@dataclass(frozen=True)
class Config:
    horizon_weeks: int = 4
    retrain_every_weeks: int = 4
    holdout_weeks: int = 8
    backtest_weeks: int = 8
    min_history_weeks: int = 13
    promotion_margin: float = 0.0
    model_name: str = "forecast_weekly_demand"
    alias: str = "champion"
    experiment: str = "/Shared/databricks-platform/{catalog}/forecasting"

    @property
    def horizons(self) -> list[int]:
        return list(range(1, self.horizon_weeks + 1))


def load_config(path: str | Path) -> Config:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    unknown = set(data) - set(Config.__dataclass_fields__)
    if unknown:
        raise ValueError(f"config: unknown keys {sorted(unknown)}")
    return Config(**data)


@dataclass(frozen=True)
class Names:
    """Catalog and schemas of one run."""

    catalog: str
    silver: str
    gold: str
    semantic: str = "semantic"

    @property
    def schemas(self) -> dict[str, str]:
        return {"silver": self.silver, "gold": self.gold}

    def table(self, definition: tables.TableDef) -> str:
        return tables.target_name(definition, self.catalog, self.schemas)

    @property
    def sales(self) -> str:
        return qualified_name(self.catalog, self.gold, SALES_FACT)

    @property
    def replenishment(self) -> str:
        return qualified_name(self.catalog, self.gold, REPLENISHMENT_FACT)

    @property
    def loss(self) -> str:
        return qualified_name(self.catalog, self.gold, LOSS_FACT)

    @property
    def product(self) -> str:
        return qualified_name(self.catalog, self.gold, PRODUCT_DIM)

    def model(self, config: Config) -> str:
        return registry.full_name(self.catalog, self.gold, config.model_name)


# ----------------------------------------------------------------------------- build-features


def daily_demand_sql(names: Names) -> str:
    """Sold units and net sales (all channels) plus lost units (STORE channel only) per
    store, channel, category and day. A product can have lost units and no sale row (empty
    shelf all day), so both sources are unioned before the category join."""
    return (
        "WITH demand AS ("
        "SELECT store_id, business_date, channel, region, product_id, "
        "CAST(units_sold AS DOUBLE) AS units_sold, CAST(net_sales AS DOUBLE) AS net_sales, "
        f"CAST(0 AS DOUBLE) AS lost_units FROM {names.sales} "
        "UNION ALL "
        "SELECT store_id, business_date, 'STORE', region, product_id, "
        "CAST(0 AS DOUBLE), CAST(0 AS DOUBLE), CAST(lost_units AS DOUBLE) "
        f"FROM {names.loss} WHERE lost_units > 0) "
        "SELECT d.store_id, CAST(d.business_date AS DATE) AS business_date, d.channel, "
        "MAX(d.region) AS region, COALESCE(p.category, 'Unknown') AS category, "
        "SUM(d.units_sold) AS units_sold, SUM(d.lost_units) AS lost_units, "
        "SUM(d.net_sales) AS net_sales "
        f"FROM demand AS d LEFT JOIN {names.product} AS p "
        "ON p.product_id = d.product_id AND p.is_current "
        "GROUP BY d.store_id, CAST(d.business_date AS DATE), d.channel, "
        "COALESCE(p.category, 'Unknown')"
    )


def build_features_step(spark: Any, names: Names, today: date | None = None) -> pd.DataFrame:
    """Weekly demand (sold + lost units) per store, channel and category; closed weeks only."""
    daily = spark.sql(daily_demand_sql(names)).toPandas()
    if daily.empty:
        raise ValueError(f"{names.sales} is empty: nothing to forecast from")
    daily["business_date"] = pd.to_datetime(daily["business_date"])
    # A week counts when its Sunday is in the data: a frozen DEV copy must not look "late".
    data_end = daily["business_date"].max() + pd.Timedelta(days=1)
    as_of = min(pd.Timestamp(today or datetime.now(UTC).date()), data_end)
    series = features.weekly_series(daily, as_of)
    tables.write_table(
        spark, tables.SERIES, series, names.catalog, names.schemas, full_replace=True
    )
    return series


def read_series(spark: Any, names: Names) -> pd.DataFrame:
    series = spark.sql(f"SELECT * FROM {names.table(tables.SERIES)}").toPandas()
    series[features.WEEK] = pd.to_datetime(series[features.WEEK])
    return series


# ----------------------------------------------------------------------------- train


def last_training(spark: Any, names: Names) -> datetime | None:
    target = names.table(tables.TRAINING_RUNS)
    if not spark.catalog.tableExists(target.replace("`", "")):
        return None
    value = spark.sql(f"SELECT MAX(trained_at) FROM {target}").collect()[0][0]
    return value.replace(tzinfo=None) if value else None


def train_step(
    spark: Any,
    names: Names,
    config: Config,
    job_run_id: str,
    force: bool = False,
    now: datetime | None = None,
    mlflow: Any | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any] | None:
    """Train when due; returns the training-run row, or None when training is not due."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    full_model = names.model(config)
    version = registry.champion_version(full_model, config.alias, mlflow)
    due, reason = model.training_due(
        last_training(spark, names), now, config.retrain_every_weeks, force, version is not None
    )
    log(f"training {'due' if due else 'skipped'}: {reason}")
    if not due:
        return None

    series = read_series(spark, names)
    frame = features.build_features(series, config.horizons)
    rows = features.training_rows(frame, config.min_history_weeks)
    result = model.train_model(rows, config.holdout_weeks)
    promote = model.should_promote(result.metrics, config.promotion_margin)
    log(f"holdout: {result.metrics}; promote={promote}")

    registry_status, new_version = "registered", None
    try:
        registry.setup(config.experiment.format(catalog=names.catalog), mlflow)
        registered = registry.register_model(
            result.model,
            full_model,
            config.alias,
            rows[features.FEATURES].head(5),
            result.metrics,
            result.params,
            promote,
            mlflow,
        )
        new_version = registered.version
        registry_status = "promoted" if registered.promoted else "registered, not promoted"
    except registry.RegistryUnavailable as exc:
        # Degrade, do not fail: scoring falls back to the seasonal-naive benchmark.
        registry_status = f"unavailable: {str(exc)[:200]}"
        log(f"WARN {registry_status}")

    row = {
        "trained_at": pd.Timestamp(now),
        "job_run_id": job_run_id or "",
        "model_name": full_model,
        "model_version": new_version or "",
        "registry_status": registry_status,
        "promoted": bool(promote and new_version),
        "train_rows": result.train_rows,
        "holdout_rows": result.holdout_rows,
        **{k: result.metrics.get(k) for k in _TRAINING_METRICS},
    }
    tables.write_table(
        spark, tables.TRAINING_RUNS, pd.DataFrame([row]), names.catalog, names.schemas
    )
    return row


_TRAINING_METRICS = (
    "holdout_wape",
    "holdout_bias",
    "holdout_benchmark_wape",
    "holdout_improvement_vs_benchmark",
)


# ----------------------------------------------------------------------------- score

# Ending of the run_id of backtest rows.
BACKTEST_SUFFIX = "-backtest"


def score_step(
    spark: Any,
    names: Names,
    config: Config,
    job_run_id: str,
    run_date: date | None = None,
    mlflow: Any | None = None,
    rebuild_backtest: bool = False,
    log: Callable[[str], None] = print,
) -> pd.DataFrame:
    """Forecast the next ``horizon_weeks`` weeks of every series and append them.

    The first run also writes the backtest. ``rebuild_backtest`` replaces it, for use after the
    sales history was reloaded: the stored benchmark comes from the history of that time.
    """
    series = read_series(spark, names)
    origin = series[features.WEEK].max()
    frame = features.build_features(series, config.horizons)
    rows = features.scoring_rows(frame, origin)
    loaded = registry.load_champion(names.model(config), config.alias, mlflow)
    if loaded is None:
        log("no champion model available: forecasting with the seasonal-naive benchmark")
        champion, version = None, None
    else:
        champion, version = loaded
        log(f"scoring with {names.model(config)} version {version} ({config.alias})")
    forecast = scoring.build_forecast(
        rows,
        series,
        champion,
        names.model(config),
        version,
        run_date or datetime.now(UTC).date(),
        job_run_id or "",
    )
    backtest_origin = None
    if config.backtest_weeks:
        backtest_origin = find_backtest_origin(spark, names, origin, rebuild_backtest)
    if backtest_origin is not None:
        backtest = scoring.backtest_forecast(
            frame,
            series,
            backtest_origin,
            config.backtest_weeks,
            run_date or datetime.now(UTC).date(),
            f"{job_run_id or ''}{BACKTEST_SUFFIX}",
        )
        log(
            f"writing a {config.backtest_weeks}-week seasonal-naive backtest "
            f"before {backtest_origin.date()}"
        )
        forecast = pd.concat([backtest, forecast], ignore_index=True)
    tables.write_table(spark, tables.FORECAST, forecast, names.catalog, names.schemas)
    return forecast


def find_backtest_origin(
    spark: Any, names: Names, origin: pd.Timestamp, rebuild: bool
) -> pd.Timestamp | None:
    """The week the backtest ends before, or None when no backtest is due.

    Without an earlier run in the forecast table it is ``origin``. With ``rebuild`` it is the week
    of the first real run, so the new backtest never replaces a forecast that was really made.
    """
    origin = pd.Timestamp(origin)
    target = names.table(tables.FORECAST)
    if not spark.catalog.tableExists(target.replace("`", "")):
        return origin
    query = (
        "SELECT MIN(as_of_week) AS first_week, "
        f"MIN(CASE WHEN run_id NOT LIKE '%{BACKTEST_SUFFIX}' THEN as_of_week END) AS first_run "
        f"FROM {target}"
    )
    first_week, first_run = spark.sql(query).collect()[0]
    if rebuild:
        return origin if first_run is None else min(origin, pd.Timestamp(first_run))
    if first_week is None or pd.Timestamp(first_week) >= origin:
        return origin
    return None


# ----------------------------------------------------------------------------- evaluate


def add_replenishment(spark: Any, names: Names, accuracy: pd.DataFrame) -> pd.DataFrame:
    """Add the scm replenishment units (supply side) to the accuracy rows.

    Reads gold.fct_scm_replenishment_week (weekly goods-issue units per store and category). The
    scm project runs before this one; without the table (or without rows) the columns stay empty.
    """
    source = names.replenishment
    if accuracy.empty or not spark.catalog.tableExists(source.replace("`", "")):
        return accuracy
    shipped = spark.sql(
        f"SELECT store_id, category, week_start AS target_week, shipped_units FROM {source}"
    ).toPandas()
    if shipped.empty:
        return accuracy
    shipped["target_week"] = pd.to_datetime(shipped["target_week"])
    return evaluation.add_replenishment(
        accuracy, shipped, shipped["target_week"].min(), shipped["target_week"].max()
    )


def evaluate_step(spark: Any, names: Names) -> pd.DataFrame:
    """Rebuild the accuracy table: every closed target week against its as-of forecast."""
    forecasts = spark.sql(f"SELECT * FROM {names.table(tables.FORECAST)}").toPandas()
    for column in ("as_of_week", "target_week", "run_date"):
        forecasts[column] = pd.to_datetime(forecasts[column])
    result = evaluation.accuracy_rows(forecasts, read_series(spark, names))
    result = add_replenishment(spark, names, result)
    tables.write_table(
        spark, tables.ACCURACY, result, names.catalog, names.schemas, full_replace=True
    )
    if not result.empty:
        summary = evaluation.summarize(
            result["actual_units"], result["forecast_units"], result["benchmark_units"]
        )
        print(f"accuracy over {len(result)} row(s): {summary}")
    return result


# ----------------------------------------------------------------------------- checks


def build_checks(names: Names) -> list[Check]:
    """Sanity and reconciliation checks over the series, forecast and accuracy tables."""
    series, fc, acc = (names.table(t) for t in (tables.SERIES, tables.FORECAST, tables.ACCURACY))
    latest = f"(SELECT MAX(as_of_week) FROM {fc})"
    last_week = f"(SELECT MAX(week_start) FROM {series})"
    view = qualified_name(names.catalog, names.semantic, "forecast_accuracy_metrics")
    return [
        Check(
            "series_not_empty",
            f"SELECT COUNT(*) FROM {series}",
            expect_positive(),
            "the weekly series has rows",
        ),
        Check(
            "series_match_sales",
            f"SELECT ROUND(ABS((SELECT SUM(units) FROM {series}) "
            f"- (SELECT COALESCE(SUM(units_sold), 0) FROM {names.sales} "
            f"WHERE business_date < date_add({last_week}, 7)) "
            f"- (SELECT COALESCE(SUM(lost_units), 0) FROM {names.loss} "
            f"WHERE business_date < date_add({last_week}, 7))), 3)",
            expect_zero(),
            "weekly series units = units sold + lost units in gold up to the last closed week",
        ),
        Check(
            "forecast_next_weeks_not_empty",
            f"SELECT COUNT(*) FROM {fc} WHERE as_of_week = {latest} AND target_week > as_of_week",
            expect_positive(),
            "the latest run forecast the next weeks",
        ),
        Check(
            "forecast_is_current",
            f"SELECT ABS(datediff({latest}, {last_week}))",
            expect_zero(),
            "the latest forecast was made at the last closed week of the data",
        ),
        Check(
            "forecast_covers_every_series",
            f"SELECT COUNT(*) FROM {series} AS s LEFT JOIN {fc} AS f "
            f"ON f.store_id = s.store_id AND f.channel = s.channel AND f.category = s.category "
            f"AND f.as_of_week = {latest} AND f.horizon_weeks = 1 "
            f"WHERE s.week_start = {last_week} AND f.store_id IS NULL",
            expect_zero(),
            "every store, channel and category has a forecast for the next week",
        ),
        Check(
            "no_negative_forecasts",
            f"SELECT COUNT(*) FROM {fc} WHERE forecast_units < 0 OR benchmark_units < 0 "
            "OR forecast_net_sales < 0",
            expect_zero(),
            "no forecast is negative",
        ),
        Check(
            "accuracy_covers_last_closed_week",
            f"SELECT CASE WHEN (SELECT MIN(as_of_week) FROM {fc}) >= {last_week} THEN 0 "
            f"WHEN (SELECT MAX(target_week) FROM {acc}) = {last_week} THEN 0 ELSE 1 END",
            expect_zero(),
            "once a forecast is a week old, the accuracy table reaches the last closed week",
        ),
        Check(
            "accuracy_matches_actuals",
            f"SELECT ABS(COALESCE((SELECT SUM(actual_units) FROM {acc} "
            f"WHERE horizon_weeks = 1), 0) "
            f"- COALESCE((SELECT SUM(s.units) FROM {series} AS s JOIN "
            f"(SELECT DISTINCT store_id, channel, category, target_week FROM {acc} "
            f"WHERE horizon_weeks = 1) AS a ON a.store_id = s.store_id AND a.channel = s.channel "
            f"AND a.category = s.category AND a.target_week = s.week_start), 0))",
            expect_zero(),
            "actual units in the accuracy table = the weekly series",
        ),
        Check(
            "tracking_signal_recomputed",
            f"SELECT COUNT(*) FROM (SELECT tracking_signal AS stored, "
            f"SUM(error) OVER w / NULLIF(AVG(abs_error) OVER w, 0) AS recomputed, "
            f"COUNT(*) OVER w AS weeks FROM {acc} "
            f"WINDOW w AS (PARTITION BY store_id, channel, category, horizon_weeks "
            f"ORDER BY target_week)) "
            f"WHERE CASE WHEN weeks < {evaluation.TS_MIN_WEEKS} OR recomputed IS NULL "
            f"THEN stored IS NOT NULL "
            f"ELSE stored IS NULL OR ABS(stored - recomputed) > 0.000001 END",
            expect_zero(),
            "the stored tracking signal = cumulative error / MAD, recomputed with a window",
        ),
        Check(
            "biased_flag_follows_the_limit",
            f"SELECT COUNT(*) FROM {acc} "
            f"WHERE is_biased <> COALESCE(ABS(tracking_signal) > {evaluation.TS_LIMIT}, FALSE)",
            expect_zero(),
            f"is_biased is exactly |tracking signal| > {evaluation.TS_LIMIT:g}",
        ),
        Check(
            "fva_matches_metric_view",
            f"SELECT ROUND(ABS(COALESCE((SELECT MEASURE(forecast_value_added) FROM {view}), 0) "
            f"- COALESCE((SELECT (SUM(abs_error_benchmark) - SUM(abs_error)) / SUM(actual_units) "
            f"FROM {acc}), 0)), 9)",
            expect_zero(),
            "forecast value added in the metric view = (benchmark error - model error) / actual",
        ),
        Check(
            "service_level_matches_metric_view",
            f"SELECT ROUND(ABS(COALESCE((SELECT MEASURE(service_level) FROM {view}), 0) "
            "- COALESCE((SELECT AVG(CASE WHEN actual_units <= forecast_units "
            f"THEN 1.0 ELSE 0.0 END) FROM {acc}), 0)), 6)",
            expect_zero(),
            "service level in the metric view = share of series-weeks with actual <= forecast",
        ),
        Check(
            "replenishment_matches_scm",
            f"SELECT ROUND(ABS(COALESCE((SELECT SUM(replenished_units) FROM {acc} "
            f"WHERE horizon_weeks = 1 AND channel = 'STORE'), 0) "
            f"- COALESCE((SELECT SUM(r.shipped_units) FROM {names.replenishment} AS r "
            f"JOIN (SELECT DISTINCT store_id, category, target_week FROM {acc} "
            f"WHERE horizon_weeks = 1 AND channel = 'STORE') AS a "
            f"ON a.store_id = r.store_id AND a.category = r.category "
            f"AND a.target_week = r.week_start), 0)), 3)",
            expect_zero(),
            "replenishment units in the accuracy table = scm shipped units of the same weeks",
        ),
    ]
