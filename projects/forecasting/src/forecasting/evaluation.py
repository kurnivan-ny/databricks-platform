"""Accuracy measures and the as-of accuracy table.

Definitions (units; ``actual`` > 0 where a share of the actual is taken):

* WAPE (weighted MAPE, the catalog's ``forecast_mape``): ``SUM|actual - forecast| / SUM(actual)``
* bias: ``SUM(forecast - actual) / SUM(actual)``  (positive = over-forecast)
* forecast accuracy: ``1 - WAPE``
* improvement vs benchmark: ``1 - WAPE(model) / WAPE(seasonal naive)``  (positive = model wins)
* forecast value added (FVA): ``WAPE(benchmark) - WAPE(model)`` in WAPE points (metric view)
* tracking signal: cumulative signed error / MAD, per series and horizon, over the target weeks
  seen so far (``|TS| > TS_LIMIT`` = biased); needs ``TS_MIN_WEEKS`` weeks of history
* service level: share of series-weeks with ``actual <= forecast`` (metric view)

Accuracy is measured on what was known then: every forecast row keeps its ``as_of_week``,
and a target week is compared with the forecast issued ``horizon`` weeks before it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

KEYS = ["store_id", "channel", "category", "target_week"]
SERIES_KEYS = ["store_id", "channel", "category", "horizon_weeks"]
TS_LIMIT = 4.0  # |tracking signal| above this = the forecast is biased
TS_MIN_WEEKS = 4  # weeks of history before a tracking signal is shown


def wape(actual: pd.Series | np.ndarray, forecast: pd.Series | np.ndarray) -> float:
    actual, forecast = np.asarray(actual, dtype=float), np.asarray(forecast, dtype=float)
    total = actual.sum()
    return float(np.abs(actual - forecast).sum() / total) if total > 0 else float("nan")


def bias(actual: pd.Series | np.ndarray, forecast: pd.Series | np.ndarray) -> float:
    actual, forecast = np.asarray(actual, dtype=float), np.asarray(forecast, dtype=float)
    total = actual.sum()
    return float((forecast - actual).sum() / total) if total > 0 else float("nan")


def improvement(model_error: float, benchmark_error: float) -> float:
    """Share of the benchmark's error the model removes (NaN when the benchmark is perfect)."""
    if not benchmark_error or np.isnan(benchmark_error) or np.isnan(model_error):
        return float("nan")
    return float(1 - model_error / benchmark_error)


def summarize(actual, forecast, benchmark) -> dict[str, float]:
    """The headline numbers of one set of forecasts."""
    model_wape, naive_wape = wape(actual, forecast), wape(actual, benchmark)
    return {
        "wape": model_wape,
        "accuracy": 1 - model_wape if not np.isnan(model_wape) else float("nan"),
        "bias": bias(actual, forecast),
        "benchmark_wape": naive_wape,
        "improvement_vs_benchmark": improvement(model_wape, naive_wape),
    }


def accuracy_rows(forecasts: pd.DataFrame, actuals: pd.DataFrame) -> pd.DataFrame:
    """One row per series, target week and horizon whose target week is closed.

    ``forecasts``: fct_forecasting_week rows (as_of_week, series keys, region, target_week,
    horizon_weeks, forecast_units, benchmark_units, forecast_net_sales, model_version,
    forecast_method, run_date). ``actuals``: closed weekly series (units, net_sales).
    Where the same target week and horizon was forecast more than once (a re-run), the
    latest as-of forecast wins.
    """
    columns = accuracy_columns()
    if forecasts.empty or actuals.empty:
        return pd.DataFrame(columns=columns)
    latest = forecasts.sort_values("as_of_week").drop_duplicates(
        [*KEYS, "horizon_weeks"], keep="last"
    )
    truth = actuals.rename(
        columns={
            "week_start": "target_week",
            "units": "actual_units",
            "net_sales": "actual_net_sales",
        }
    )[[*KEYS, "actual_units", "actual_net_sales"]]
    joined = latest.merge(truth, on=KEYS, how="inner")
    joined["error"] = joined["forecast_units"] - joined["actual_units"]
    joined["abs_error"] = joined["error"].abs()
    joined["abs_error_benchmark"] = (joined["benchmark_units"] - joined["actual_units"]).abs()
    positive = joined["actual_units"] > 0
    joined["abs_pct_error"] = (joined["abs_error"] / joined["actual_units"]).where(positive)
    joined = add_tracking_signal(joined)
    return joined[columns].sort_values([*KEYS, "horizon_weeks"]).reset_index(drop=True)


def add_tracking_signal(frame: pd.DataFrame) -> pd.DataFrame:
    """Add ``tracking_signal`` (cumulative error / MAD) and ``is_biased`` per series and horizon."""
    frame = frame.sort_values([*SERIES_KEYS, "target_week"]).copy()
    grouped = frame.groupby(SERIES_KEYS, sort=False)
    cumulative = grouped["error"].cumsum()
    mad = grouped["abs_error"].cumsum() / (grouped.cumcount() + 1)
    signal = (cumulative / mad.where(mad > 0)).where(grouped.cumcount() + 1 >= TS_MIN_WEEKS)
    frame["tracking_signal"] = signal
    frame["is_biased"] = signal.abs() > TS_LIMIT
    return frame


def accuracy_columns() -> list[str]:
    return [
        "as_of_week",
        "store_id",
        "channel",
        "category",
        "region",
        "target_week",
        "horizon_weeks",
        "actual_units",
        "forecast_units",
        "benchmark_units",
        "actual_net_sales",
        "forecast_net_sales",
        "error",
        "abs_error",
        "abs_error_benchmark",
        "abs_pct_error",
        "model_version",
        "forecast_method",
        "run_date",
        "tracking_signal",
        "is_biased",
    ]
