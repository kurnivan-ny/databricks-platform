"""Forecasting: pure pandas/numpy logic on small synthetic data (no Spark, no MLflow server)."""

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from forecasting import evaluation, features, model, pipeline, registry, scoring, tables

WEEK0 = pd.Timestamp("2025-01-06")  # a Monday


def daily_sales(weeks=130, stores=("S001", "S002"), seed=3, gap=None) -> pd.DataFrame:
    """Daily rows per store and category: a yearly season, growth and noise per store."""
    rng = np.random.default_rng(seed)
    rows = []
    for store_no, store in enumerate(stores):
        base = 200 + 150 * store_no
        for w in range(weeks):
            if gap and w in gap:
                continue
            season = 1 + 0.3 * np.sin(2 * np.pi * w / 52)
            weekly = base * season * (1 + 0.002 * w) * rng.normal(1, 0.05)
            for d in range(7):
                rows.append(
                    {
                        "store_id": store,
                        "business_date": WEEK0 + pd.Timedelta(days=7 * w + d),
                        "channel": "STORE",
                        "category": "Food",
                        "region": "North" if store_no == 0 else "South",
                        "units_sold": weekly / 7,
                        "net_sales": weekly / 7 * 10,
                    }
                )
    return pd.DataFrame(rows)


def as_of_after(weeks):
    """The Monday after ``weeks`` full weeks of data."""
    return WEEK0 + pd.Timedelta(days=7 * weeks)


# ------------------------------------------------------------------ weekly series


def test_week_start_is_monday_and_last_closed_week_skips_the_open_week():
    dates = pd.Series(pd.to_datetime(["2025-01-06", "2025-01-12", "2025-01-13"]))
    assert list(features.week_start(dates).dt.strftime("%Y-%m-%d")) == [
        "2025-01-06",
        "2025-01-06",
        "2025-01-13",
    ]
    # Monday run: the week that ended yesterday is closed; Wednesday run: same.
    assert features.last_closed_week("2025-01-13") == pd.Timestamp("2025-01-06")
    assert features.last_closed_week("2025-01-15") == pd.Timestamp("2025-01-06")


def test_weekly_series_keeps_closed_weeks_and_fills_gaps_with_zero():
    daily = daily_sales(weeks=6, stores=("S001",), gap={2})
    open_week = daily.iloc[-1:].copy()  # a day in a week that is not over yet
    open_week["business_date"] = as_of_after(6) + pd.Timedelta(days=1)
    series = features.weekly_series(
        pd.concat([daily, open_week]), as_of_after(6) + pd.Timedelta(days=2)
    )
    assert len(series) == 6  # the open week is excluded
    assert series["week_start"].is_monotonic_increasing
    assert series.loc[2, "units"] == 0 and series.loc[2, "net_sales"] == 0  # the gap week
    assert (series.loc[[0, 1, 3], "units"] > 0).all()
    assert set(series["category"]) == {"Food"} and set(series["region"]) == {"North"}
    assert (series["lost_units"] == 0).all()  # no lost_units column in = none lost


def test_demand_is_units_sold_plus_lost_units_per_category():
    days = pd.date_range(WEEK0, periods=7)
    rows = []
    for category, sold, lost in (("Food", 10.0, 2.0), ("Toys", 5.0, 0.0)):
        for day in days:
            rows.append(
                {
                    "store_id": "S001",
                    "business_date": day,
                    "channel": "STORE",
                    "category": category,
                    "region": "North",
                    "units_sold": sold,
                    "lost_units": lost,
                    "net_sales": sold * 10,
                }
            )
    # lost units on a day without any sale of that product still count
    rows.append({**rows[0], "units_sold": 0.0, "lost_units": 3.0, "net_sales": 0.0})
    series = features.weekly_series(pd.DataFrame(rows), as_of_after(1) + pd.Timedelta(days=1))
    by_category = series.set_index("category")
    assert len(series) == 2  # one series per category
    assert by_category.loc["Food", "units"] == 7 * 12 + 3
    assert by_category.loc["Food", "lost_units"] == 7 * 2 + 3
    assert by_category.loc["Toys", "units"] == 35
    assert by_category.loc["Food", "net_sales"] == 700


def test_weekly_series_starts_each_series_at_its_first_sale():
    daily = daily_sales(weeks=8)
    late = daily[(daily["store_id"] == "S002") & (daily["business_date"] >= as_of_after(3))]
    daily = pd.concat([daily[daily["store_id"] == "S001"], late])
    series = features.weekly_series(daily, as_of_after(8))
    firsts = series.groupby("store_id")["week_start"].min()
    assert firsts["S001"] == WEEK0 and firsts["S002"] == as_of_after(3)


# ------------------------------------------------------------------ features


@pytest.fixture(scope="module")
def series():
    return features.weekly_series(daily_sales(), as_of_after(130))


@pytest.fixture(scope="module")
def frame(series):
    return features.build_features(series, [1, 2, 3, 4])


def test_features_describe_the_target_week_with_only_past_inputs(series, frame):
    one = frame[(frame["store_id"] == "S001") & (frame["horizon"] == 2)]
    row = one[one["origin_week"] == WEEK0 + pd.Timedelta(days=7 * 70)].iloc[0]
    units = series[series["store_id"] == "S001"].set_index("week_start")["units"]
    origin, target = row["origin_week"], row["target_week"]
    assert target == origin + pd.Timedelta(days=14)
    assert row["target_units"] == pytest.approx(units[target])
    assert row["lag0"] * row["scale"] == pytest.approx(units[origin])
    assert row["lag3"] * row["scale"] == pytest.approx(units[origin - pd.Timedelta(days=21)])
    ly = target - pd.Timedelta(days=7 * 52)
    assert row["ly_target"] * row["scale"] == pytest.approx(units[ly])
    assert row["benchmark"] == pytest.approx(units[ly])  # seasonal naive = same week last year
    assert row["week_of_year"] == target.isocalendar().week
    assert row["scale"] == pytest.approx(
        units[origin - pd.Timedelta(days=7 * 12) : origin].mean()  # last 13 weeks
    )


def test_new_series_fall_back_to_the_recent_level_and_keep_nan_last_year(frame):
    early = frame[
        (frame["store_id"] == "S001") & (frame["origin_week"] == WEEK0 + pd.Timedelta(days=70))
    ]
    assert early["ly_target"].isna().all() and early["ly_mean3"].isna().all()
    assert (early["benchmark"] > 0).all()


def test_future_targets_are_unknown_and_scoring_rows_are_the_last_closed_week(series, frame):
    last = series["week_start"].max()
    rows = features.scoring_rows(frame, last)
    assert len(rows) == 2 * 4  # two series, four horizons
    assert rows["target_units"].isna().all()
    assert set(rows["horizon"]) == {1.0, 2.0, 3.0, 4.0}
    assert (rows["target_week"] > last).all()
    assert features.training_rows(frame)["target_units"].notna().all()


def test_online_channel_and_promo_intensity_are_features(series):
    online = series.assign(channel="ONLINE")
    promo = online[["store_id", "channel", "category", "week_start"]].assign(promo_intensity=0.5)
    out = features.build_features(online, [1], promo)
    assert (out["is_online"] == 1.0).all()
    assert (out.loc[out["target_week"].isin(promo["week_start"]), "promo_intensity"] == 0.5).all()
    assert features.build_features(series, [1])["promo_intensity"].eq(0.0).all()


# ------------------------------------------------------------------ model


def test_model_beats_the_seasonal_naive_benchmark_on_the_holdout(frame):
    rows = features.training_rows(frame)
    result = model.train_model(rows, holdout_weeks=8)
    metrics = result.metrics
    assert result.train_rows > 0 and result.holdout_rows > 0
    assert metrics["holdout_wape"] < metrics["holdout_benchmark_wape"]
    assert metrics["holdout_improvement_vs_benchmark"] > 0.1
    assert metrics["holdout_wape"] < 0.15
    assert model.should_promote(metrics)
    units = model.predict_units(result.model, rows)
    assert (units >= 0).all() and len(units) == len(rows)


def test_holdout_split_is_in_time_without_overlap(frame):
    rows = features.training_rows(frame)
    train, holdout = model.split_holdout(rows, 8)
    cutoff = rows["target_week"].max() - pd.Timedelta(days=56)
    assert train["target_week"].max() <= cutoff < holdout["origin_week"].min()


def test_promotion_needs_a_real_improvement():
    assert model.should_promote({"holdout_improvement_vs_benchmark": 0.2}, margin=0.1)
    assert not model.should_promote({"holdout_improvement_vs_benchmark": 0.05}, margin=0.1)
    assert not model.should_promote({"holdout_improvement_vs_benchmark": float("nan")})
    assert not model.should_promote({})


def test_training_is_due_weekly_cadence_force_or_no_champion():
    now = datetime(2026, 12, 14, 8)
    assert model.training_due(None, now, 4)[0]
    assert model.training_due(datetime(2026, 12, 7), now, 4, has_champion=False)[0]
    assert model.training_due(datetime(2026, 12, 7), now, 4, force=True)[0]
    assert not model.training_due(datetime(2026, 12, 7), now, 4)[0]
    assert model.training_due(datetime(2026, 11, 16), now, 4)[0]  # 28 days


def test_a_seasonal_pattern_the_model_missed_would_not_be_promoted():
    flat = {"holdout_improvement_vs_benchmark": -0.2}
    assert not model.should_promote(flat)


# ------------------------------------------------------------------ scoring


class ConstantRatio:
    def predict(self, x):
        return np.full(len(x), 1.5)


def test_scoring_without_a_champion_uses_the_benchmark(series, frame):
    rows = features.scoring_rows(frame, series["week_start"].max())
    out = scoring.build_forecast(rows, series, None, "m", None, date(2026, 12, 14), "run1")
    assert set(out["forecast_method"]) == {"seasonal_naive"}
    assert set(out["model_version"]) == {scoring.BENCHMARK_VERSION}
    assert (out["forecast_units"] == out["benchmark_units"]).all()
    assert list(out.columns) == scoring.FORECAST_COLUMNS
    assert out["is_latest_run"].all()


def test_scoring_with_a_model_scales_the_ratio_and_prices_the_units(series, frame):
    rows = features.scoring_rows(frame, series["week_start"].max())
    out = scoring.build_forecast(
        rows, series, ConstantRatio(), "dev.gold.m", "7", date(2026, 12, 14), "run1"
    )
    assert set(out["forecast_method"]) == {"model"} and set(out["model_version"]) == {"7"}
    assert set(out["model_name"]) == {"dev.gold.m"}
    scale = rows.sort_values(["store_id", "horizon"])["scale"].to_numpy()
    assert out["forecast_units"].to_numpy() == pytest.approx(1.5 * scale)
    assert out["forecast_net_sales"].to_numpy() == pytest.approx(out["forecast_units"] * 10)
    assert (out["horizon_weeks"] == out["horizon_weeks"].astype(int)).all()
    assert (
        out["target_week"] == out["as_of_week"] + pd.to_timedelta(7 * out["horizon_weeks"], "D")
    ).all()
    assert set(out["region"]) == {"North", "South"}


def test_the_forecast_is_never_negative():
    class Negative:
        def predict(self, x):
            return np.full(len(x), -3.0)

    rows = pd.DataFrame({c: [1.0] for c in features.FEATURES} | {"scale": [10.0]})
    assert model.predict_units(Negative(), rows)[0] == 0.0


# ------------------------------------------------------------------ evaluation


def test_wape_bias_and_improvement():
    actual, forecast = [100, 100, 0], [110, 80, 10]
    assert evaluation.wape(actual, forecast) == pytest.approx(40 / 200)
    assert evaluation.bias(actual, forecast) == pytest.approx(0 / 200)
    assert evaluation.bias([100], [150]) == pytest.approx(0.5)
    assert np.isnan(evaluation.wape([0, 0], [1, 1]))
    assert evaluation.improvement(0.1, 0.2) == pytest.approx(0.5)
    assert np.isnan(evaluation.improvement(0.1, 0.0))
    summary = evaluation.summarize([100, 100], [90, 110], [50, 150])
    assert summary["wape"] == pytest.approx(0.1) and summary["accuracy"] == pytest.approx(0.9)
    assert summary["benchmark_wape"] == pytest.approx(0.5)
    assert summary["improvement_vs_benchmark"] == pytest.approx(0.8)


def forecast_rows(as_of, target, horizon, units, benchmark, run=1):
    return {
        "as_of_week": pd.Timestamp(as_of),
        "store_id": "S001",
        "channel": "STORE",
        "category": "ALL",
        "region": "North",
        "target_week": pd.Timestamp(target),
        "horizon_weeks": horizon,
        "forecast_units": units,
        "benchmark_units": benchmark,
        "forecast_net_sales": units * 10,
        "model_version": "1",
        "forecast_method": "model",
        "run_date": pd.Timestamp("2026-12-14") + pd.Timedelta(days=run),
    }


def test_accuracy_is_measured_on_the_forecast_made_then():
    forecasts = pd.DataFrame(
        [
            forecast_rows("2025-01-06", "2025-01-13", 1, 90, 80),
            forecast_rows("2025-01-06", "2025-01-20", 2, 120, 80),
            # a re-run of the same as-of week for the same target and horizon is not double counted
            forecast_rows("2025-01-06", "2025-01-13", 1, 100, 80, run=2),
            forecast_rows("2025-01-13", "2025-01-20", 1, 105, 80),
            forecast_rows("2025-01-13", "2025-01-27", 2, 130, 80),  # target week still open
        ]
    )
    actuals = pd.DataFrame(
        {
            "store_id": "S001",
            "channel": "STORE",
            "category": "ALL",
            "week_start": pd.to_datetime(["2025-01-13", "2025-01-20"]),
            "units": [100.0, 110.0],
            "net_sales": [1000.0, 1100.0],
        }
    )
    out = evaluation.accuracy_rows(forecasts, actuals)
    assert list(out.columns) == evaluation.accuracy_columns()
    assert len(out) == 3  # (13 Jan, +1), (20 Jan, +1), (20 Jan, +2); 27 Jan is not closed
    first = out[(out["target_week"] == "2025-01-13") & (out["horizon_weeks"] == 1)].iloc[0]
    assert first["forecast_units"] == 100 and first["error"] == 0 and first["abs_error"] == 0
    assert first["abs_error_benchmark"] == 20
    h2 = out[out["horizon_weeks"] == 2].iloc[0]
    assert h2["error"] == 10 and h2["abs_pct_error"] == pytest.approx(10 / 110)
    assert evaluation.accuracy_rows(forecasts.iloc[0:0], actuals).empty


def test_zero_actual_weeks_have_no_percentage_error():
    forecasts = pd.DataFrame([forecast_rows("2025-01-06", "2025-01-13", 1, 5, 0)])
    actuals = pd.DataFrame(
        {
            "store_id": ["S001"],
            "channel": ["STORE"],
            "category": ["ALL"],
            "week_start": pd.to_datetime(["2025-01-13"]),
            "units": [0.0],
            "net_sales": [0.0],
        }
    )
    out = evaluation.accuracy_rows(forecasts, actuals)
    assert out["abs_error"].iloc[0] == 5 and np.isnan(out["abs_pct_error"].iloc[0])


# ------------------------------------------------------------------ registry (fake MLflow)


class FakeMlflow:
    """Just enough of the mlflow API the registry module calls."""

    def __init__(self, fail=None, versions=0):
        self.calls, self.fail, self.aliases, self.versions = [], fail, {}, versions
        self.sklearn = self
        self.models = self

    def set_registry_uri(self, uri):
        self.calls.append(("registry_uri", uri))
        if self.fail == "uri":
            raise RuntimeError("registry unavailable")

    def set_experiment(self, name):
        self.calls.append(("experiment", name))

    def start_run(self):
        mlflow = self

        class Run:
            info = type("Info", (), {"run_id": "run-1"})()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        mlflow.versions += 1
        return Run()

    def log_params(self, params):
        self.calls.append(("params", sorted(params)))

    def log_metrics(self, metrics):
        self.calls.append(("metrics", sorted(metrics)))

    def infer_signature(self, x, y):
        return "signature"

    def log_model(self, model, artifact_path, signature, registered_model_name):
        self.calls.append(("log_model", registered_model_name, signature))

    def load_model(self, uri):
        self.calls.append(("load", uri))
        return "model-object"

    def MlflowClient(self):
        return self

    def search_model_versions(self, query):
        return [type("V", (), {"version": str(self.versions), "run_id": "run-1"})()]

    def set_registered_model_alias(self, name, alias, version):
        self.aliases[alias] = version

    def get_model_version_by_alias(self, name, alias):
        if alias not in self.aliases:
            raise KeyError("no such alias")
        return type("V", (), {"version": self.aliases[alias]})()


class Predictor:
    def predict(self, x):
        return np.zeros(len(x))


def test_registering_logs_the_run_and_moves_the_alias_only_when_promoted():
    mlflow = FakeMlflow()
    sample = pd.DataFrame({"a": [1.0]})
    result = registry.register_model(
        Predictor(),
        "dev.gold.m",
        "champion",
        sample,
        {"holdout_wape": 0.1},
        {"depth": 4},
        True,
        mlflow,
    )
    assert (result.version, result.promoted) == ("1", True)
    assert mlflow.aliases == {"champion": "1"}
    assert ("registry_uri", registry.REGISTRY_URI) in mlflow.calls
    assert ("log_model", "dev.gold.m", "signature") in mlflow.calls
    result = registry.register_model(
        Predictor(), "dev.gold.m", "champion", sample, {}, {}, False, mlflow
    )
    assert (result.version, result.promoted) == ("2", False)
    assert mlflow.aliases == {"champion": "1"}  # the champion stays


def test_champion_lookup_and_load_degrade_to_none():
    mlflow = FakeMlflow()
    assert registry.champion_version("dev.gold.m", "champion", mlflow) is None
    assert registry.load_champion("dev.gold.m", "champion", mlflow) is None
    mlflow.aliases["champion"] = "3"
    assert registry.load_champion("dev.gold.m", "champion", mlflow) == ("model-object", "3")
    assert ("load", "models:/dev.gold.m@champion") in mlflow.calls
    assert registry.load_champion("dev.gold.m", "champion", FakeMlflow(fail="uri")) is None


def test_an_unavailable_registry_raises_one_clear_error():
    with pytest.raises(registry.RegistryUnavailable):
        registry.register_model(
            Predictor(),
            "dev.gold.m",
            "champion",
            pd.DataFrame(),
            {},
            {},
            True,
            FakeMlflow(fail="uri"),
        )
    with pytest.raises(registry.RegistryUnavailable):
        registry.setup("/Shared/x", FakeMlflow(fail="uri"), mkdirs=lambda path: None)
    assert registry.full_name("dev", "gold", "m") == "dev.gold.m"


def test_setup_creates_the_experiment_folder_before_setting_the_experiment():
    made, mlflow = [], FakeMlflow()
    registry.setup("/Shared/databricks-platform/dev/forecasting", mlflow, mkdirs=made.append)
    assert made == ["/Shared/databricks-platform/dev"]
    assert ("experiment", "/Shared/databricks-platform/dev/forecasting") in mlflow.calls


def test_a_folder_that_cannot_be_created_means_no_registry():
    def refuse(path):
        raise PermissionError(path)

    with pytest.raises(registry.RegistryUnavailable):
        registry.setup("/Shared/a/b", FakeMlflow(), mkdirs=refuse)


# ------------------------------------------------------------------ tables


def test_table_columns_match_what_the_code_produces(series, frame):
    rows = features.scoring_rows(frame, series["week_start"].max())
    forecast = scoring.build_forecast(rows, series, None, "m", None, date(2026, 12, 14), "r")
    assert tables.FORECAST.column_names == list(forecast.columns)
    assert tables.ACCURACY.column_names == evaluation.accuracy_columns()
    assert tables.SERIES.column_names == list(series.columns)
    for definition in tables.ALL_TABLES:
        assert "'" not in definition.comment


def test_rows_become_plain_python_values(series, frame):
    rows = features.scoring_rows(frame, series["week_start"].max())
    forecast = scoring.build_forecast(rows, series, None, "m", None, date(2026, 12, 14), "r")
    forecast.loc[0, "region"] = np.nan
    out = tables.rows_for(tables.FORECAST, forecast)
    columns = tables.FORECAST.column_names
    first = dict(zip(columns, out[0], strict=True))
    assert first["region"] is None
    assert type(first["as_of_week"]) is date and type(first["horizon_weeks"]) is int
    assert type(first["forecast_units"]) is float and first["is_latest_run"] is True


class RecordingFrame:
    def __init__(self, spark, rows, schema):
        self.spark, self.rows, self.schema = spark, rows, schema
        self.write = self

    def mode(self, mode):
        self.spark.statements.append(f"write {mode}")
        return self

    def saveAsTable(self, name):
        self.spark.statements.append(f"saveAsTable {name} ({len(self.rows)} rows)")


class RecordingSpark:
    def __init__(self):
        self.statements = []

    def sql(self, statement):
        self.statements.append(statement)

    def createDataFrame(self, rows, schema):
        return RecordingFrame(self, rows, schema)


def test_forecast_history_is_replaced_per_run_week_and_region_is_tagged(series, frame):
    rows = features.scoring_rows(frame, series["week_start"].max())
    forecast = scoring.build_forecast(rows, series, None, "m", None, date(2026, 12, 14), "r")
    spark = RecordingSpark()
    count = tables.write_table(
        spark,
        tables.FORECAST,
        forecast,
        "dev",
        {"silver": "silver", "gold": "gold"},
        log=lambda m: None,
    )
    assert count == len(forecast)
    sql = spark.statements
    assert sql[0].startswith("CREATE TABLE IF NOT EXISTS `dev`.`gold`.`fct_forecasting_week`")
    delete = next(s for s in sql if s.startswith("DELETE FROM"))
    assert f"`as_of_week` = DATE'{series['week_start'].max().date()}'" in delete
    assert any("saveAsTable dev.gold.fct_forecasting_week" in s for s in sql)
    assert any(
        s.startswith("UPDATE `dev`.`gold`.`fct_forecasting_week` SET is_latest_run") for s in sql
    )
    assert any("ALTER COLUMN `region` SET TAGS ('row_scope' = 'region')" in s for s in sql)


def test_full_replace_empties_the_table_first(series):
    spark = RecordingSpark()
    tables.write_table(
        spark,
        tables.SERIES,
        series,
        "dev",
        {"silver": "silver", "gold": "gold"},
        log=lambda m: None,
        full_replace=True,
    )
    assert "DELETE FROM `dev`.`silver`.`forecasting_series_week`" in spark.statements


def test_the_backtest_forecasts_past_weeks_with_the_benchmark_only(series, frame):
    origin = series["week_start"].max()
    out = scoring.backtest_forecast(frame, series, origin, 3, date(2026, 12, 14), "r-backtest")
    weeks = sorted(out["as_of_week"].unique())
    assert weeks == [origin - pd.Timedelta(weeks=k) for k in (3, 2, 1)]
    assert set(out["forecast_method"]) == {scoring.METHOD_BENCHMARK}
    assert (out["forecast_units"] == out["benchmark_units"]).all()
    assert not out["is_latest_run"].any()
    assert list(out.columns) == scoring.FORECAST_COLUMNS
    accuracy = evaluation.accuracy_rows(out, series)
    assert not accuracy.empty  # closed target weeks can be measured at once


def test_no_backtest_when_the_history_is_too_short(series, frame):
    origin = frame["origin_week"].min()
    out = scoring.backtest_forecast(frame, series, origin, 4, date(2026, 12, 14), "r")
    assert out.empty and list(out.columns) == scoring.FORECAST_COLUMNS


class RunHistorySpark:
    """Answers the query for the first week and the first real run in the forecast table."""

    def __init__(self, first_week=None, first_run=None, exists=True):
        self.row, self.exists, self.catalog = (first_week, first_run), exists, self

    def tableExists(self, name):
        return self.exists

    def sql(self, statement):
        return self

    def collect(self):
        return [self.row]


@pytest.mark.parametrize(
    ("history", "rebuild", "expected"),
    [
        (RunHistorySpark(exists=False), False, "2026-12-14"),
        (RunHistorySpark(), False, "2026-12-14"),  # empty table
        (RunHistorySpark(date(2026, 12, 14), date(2026, 12, 14)), False, "2026-12-14"),  # re-run
        (RunHistorySpark(date(2026, 10, 12), date(2026, 12, 7)), False, None),
        (RunHistorySpark(date(2026, 10, 12), date(2026, 12, 7)), True, "2026-12-07"),
        (RunHistorySpark(date(2026, 10, 12), None), True, "2026-12-14"),  # backtest rows only
    ],
)
def test_the_backtest_ends_before_the_first_real_run(history, rebuild, expected):
    names = pipeline.Names("dev", "silver", "gold", "semantic")
    origin = pd.Timestamp("2026-12-14")
    found = pipeline.find_backtest_origin(history, names, origin, rebuild)
    assert found == (None if expected is None else pd.Timestamp(expected))


def _accuracy_input(errors):
    """Weekly forecasts of one series, 100 units a week, forecast = 100 + error."""
    weeks = pd.date_range("2025-01-06", periods=len(errors), freq="7D")
    forecasts = pd.DataFrame(
        [
            forecast_rows(str((w - pd.Timedelta(days=7)).date()), str(w.date()), 1, 100 + e, 90)
            for w, e in zip(weeks, errors, strict=True)
        ]
    )
    actuals = pd.DataFrame(
        {
            "store_id": "S001",
            "channel": "STORE",
            "category": "ALL",
            "week_start": weeks,
            "units": 100.0,
            "net_sales": 1000.0,
        }
    )
    return forecasts, actuals


def test_tracking_signal_flags_a_one_sided_forecast():
    forecasts, actuals = _accuracy_input([10, 10, 10, 10, 10, 10])
    out = evaluation.accuracy_rows(forecasts, actuals)
    assert out["tracking_signal"].iloc[:3].isna().all()  # fewer than 4 weeks of history
    assert out["tracking_signal"].iloc[3] == pytest.approx(4.0)  # 40 / MAD 10
    assert out["tracking_signal"].iloc[5] == pytest.approx(6.0)
    assert list(out["is_biased"]) == [False, False, False, False, True, True]


def test_tracking_signal_stays_small_when_errors_cancel():
    forecasts, actuals = _accuracy_input([10, -10, 10, -10, 10, -10])
    out = evaluation.accuracy_rows(forecasts, actuals)
    assert out["tracking_signal"].abs().max() <= 1.0
    assert not out["is_biased"].any()


def test_tracking_signal_is_empty_for_a_perfect_forecast():
    forecasts, actuals = _accuracy_input([0, 0, 0, 0, 0])
    out = evaluation.accuracy_rows(forecasts, actuals)
    assert out["tracking_signal"].isna().all() and not out["is_biased"].any()


def test_new_table_columns_are_added_to_an_older_table():
    class Existing:
        columns = tuple(n for n, _ in tables.ACCURACY.columns[:-4])

    class Spark(RecordingSpark):
        def sql(self, statement):
            super().sql(statement)
            return Existing() if statement.startswith("SELECT * FROM") else None

    spark = Spark()
    tables.write_table(
        spark,
        tables.ACCURACY,
        pd.DataFrame(columns=tables.ACCURACY.column_names),
        "dev",
        {"silver": "silver", "gold": "gold"},
        log=lambda m: None,
    )
    alter = next(s for s in spark.statements if s.startswith("ALTER TABLE"))
    assert "`tracking_signal` DOUBLE, `is_biased` BOOLEAN, `replenished_units` DOUBLE" in alter


def test_replenishment_is_added_to_store_rows_against_the_store_forecast():
    forecasts, actuals = _accuracy_input([0, 0, 0])
    online = forecasts.copy()
    online["channel"] = "ONLINE"
    online["forecast_units"] = 10
    accuracy = evaluation.accuracy_rows(
        pd.concat([forecasts, online], ignore_index=True),
        pd.concat([actuals, actuals.assign(channel="ONLINE")], ignore_index=True),
    )
    weeks = sorted(accuracy["target_week"].unique())
    shipped = pd.DataFrame(
        {
            "store_id": "S001",
            "category": "ALL",
            "target_week": [weeks[0], weeks[1]],
            "shipped_units": [90.0, 120.0],
        }
    )
    out = evaluation.add_replenishment(accuracy, shipped, weeks[0], weeks[2])
    assert list(out.columns) == evaluation.accuracy_columns()
    store = out[out["channel"] == "STORE"].sort_values("target_week")
    assert list(store["replenished_units"]) == [
        90.0,
        120.0,
        0.0,
    ]  # no shipment in a covered week = 0
    assert list(store["replenishment_forecast_units"]) == [110.0] * 3  # STORE 100 + ONLINE 10
    assert out[out["channel"] == "ONLINE"]["replenished_units"].isna().all()
    # weeks outside the scm data stay empty
    later = evaluation.add_replenishment(accuracy, shipped, weeks[0], weeks[1])
    third = later[(later["channel"] == "STORE") & (later["target_week"] == weeks[2])]
    assert third["replenished_units"].isna().all()
    assert evaluation.add_replenishment(accuracy, shipped.iloc[0:0], weeks[0], weeks[2]).equals(
        accuracy
    )
