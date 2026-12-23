"""Turn scoring rows into ``fct_forecasting_week`` rows (model, or seasonal naive as fallback)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from forecasting.features import SERIES_KEYS, WEEK
from forecasting.model import predict_units, seasonal_naive

METHOD_MODEL = "model"
METHOD_BENCHMARK = "seasonal_naive"
BENCHMARK_VERSION = "seasonal_naive"
PRICE_WEEKS = 13

FORECAST_COLUMNS = [
    "as_of_week",
    *SERIES_KEYS,
    "region",
    "target_week",
    "horizon_weeks",
    "forecast_units",
    "benchmark_units",
    "forecast_net_sales",
    "model_name",
    "model_version",
    "forecast_method",
    "run_date",
    "run_id",
    "is_latest_run",
]


def unit_prices(series: pd.DataFrame, weeks: int = PRICE_WEEKS) -> pd.DataFrame:
    """Average net sales per unit over each series' last ``weeks`` weeks, with its region."""
    recent = series.sort_values(WEEK).groupby(SERIES_KEYS, sort=False).tail(weeks)
    totals = recent.groupby(SERIES_KEYS, as_index=False).agg(
        units=("units", "sum"), net_sales=("net_sales", "sum"), region=("region", "last")
    )
    totals["unit_price"] = (
        totals["net_sales"] / totals["units"].where(totals["units"] > 0)
    ).fillna(0.0)
    return totals[[*SERIES_KEYS, "region", "unit_price"]]


def build_forecast(
    rows: pd.DataFrame,
    series: pd.DataFrame,
    model: Any | None,
    model_name: str,
    model_version: str | None,
    run_date: date,
    run_id: str,
) -> pd.DataFrame:
    """Forecast of every series and horizon from the scoring rows of one origin week.

    Without a model the seasonal-naive benchmark is the forecast and ``forecast_method``
    says so; with one, ``benchmark_units`` still holds the benchmark for comparison.
    """
    if rows.empty:
        return pd.DataFrame(columns=FORECAST_COLUMNS)
    out = rows.merge(unit_prices(series), on=SERIES_KEYS, how="left")
    benchmark = seasonal_naive(out)
    if model is None:
        units, method, version, name = benchmark, METHOD_BENCHMARK, BENCHMARK_VERSION, ""
    else:
        units, method, version, name = (
            predict_units(model, out),
            METHOD_MODEL,
            str(model_version),
            model_name,
        )
    out["as_of_week"] = out["origin_week"]
    out["horizon_weeks"] = out["horizon"].astype(int)
    out["forecast_units"] = units
    out["benchmark_units"] = benchmark
    out["forecast_net_sales"] = out["forecast_units"] * out["unit_price"].fillna(0.0)
    out["model_name"] = name
    out["model_version"] = version
    out["forecast_method"] = method
    out["run_date"] = pd.Timestamp(run_date)
    out["run_id"] = run_id
    out["is_latest_run"] = True  # the table moves the flag when a newer as_of_week arrives
    return out[FORECAST_COLUMNS].sort_values([*SERIES_KEYS, "horizon_weeks"]).reset_index(drop=True)


def backtest_forecast(
    frame: pd.DataFrame,
    series: pd.DataFrame,
    origin: pd.Timestamp,
    weeks: int,
    run_date: date,
    run_id: str,
) -> pd.DataFrame:
    """Seasonal-naive forecasts made "as of" each of the ``weeks`` closed weeks before ``origin``.

    Written when the forecast table has no earlier run (or on request, see score_step), so the
    accuracy table has closed weeks to measure from the first run (and in DEV, whose frozen data
    never closes a new week). The benchmark only uses last year's units, so it has no
    look-ahead; the model is not used because the champion was fitted on these weeks.
    """
    blocks = []
    for k in range(1, weeks + 1):
        rows = frame[frame["origin_week"] == pd.Timestamp(origin) - pd.Timedelta(weeks=k)]
        if not rows.empty:
            blocks.append(build_forecast(rows, series, None, "", None, run_date, run_id))
    if not blocks:
        return pd.DataFrame(columns=FORECAST_COLUMNS)
    out = pd.concat(blocks, ignore_index=True)
    out["is_latest_run"] = False
    return out
