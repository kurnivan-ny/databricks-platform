"""Weekly series and the feature table (one row per series, origin week and horizon).

A *series* is one store, channel (``STORE`` or ``ONLINE``) and product category. A *week*
starts on Monday and counts only when it is over (a closed week).

The weekly ``units`` are *demand*: units sold plus lost units (stockouts; physical stores
only, the online channel has none). The forecast and the actuals it is judged against use
the same definition, so a stockout does not teach the model that demand was low.

For an *origin* week ``o`` (the last week the forecaster knows) and a horizon ``h``
(1 .. N weeks ahead) the row describes target week ``o + h``:

* recent level: units of the last 4 weeks (``lag0`` .. ``lag3``) and their mean;
* last year: units of the same week one year earlier (52 weeks) and its two neighbours, and
  the year-on-year trend of the recent level;
* calendar: week of year and month of the target week, horizon, channel;
* promotion intensity: ``promo_intensity`` (0 until the merchandising project publishes it).

Every units feature is divided by the series ``scale`` (mean of the last 13 weeks) and the
model predicts the ratio ``target / scale``, so one small model serves big and small stores.
Missing values (no last year yet) stay NaN: the model handles them natively.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

SERIES_KEYS = ["store_id", "channel", "category"]
WEEK = "week_start"
DEFAULT_CATEGORY = "ALL"
LY_WEEKS = 52

# Model inputs, in the order the model is trained on. All units features are ratios of `scale`.
FEATURES = [
    "lag0",
    "lag1",
    "lag2",
    "lag3",
    "mean4",
    "ly_target",
    "ly_mean3",
    "ly_trend",
    "horizon",
    "week_of_year",
    "month",
    "is_online",
    "promo_intensity",
]


def week_start(dates: pd.Series) -> pd.Series:
    """Monday of the week of each date."""
    dates = pd.to_datetime(dates).dt.normalize()
    return dates - pd.to_timedelta(dates.dt.day_of_week, unit="D")


def last_closed_week(as_of: pd.Timestamp | str) -> pd.Timestamp:
    """Start of the last complete Monday-Sunday week before ``as_of``.

    A run on a Monday counts the week that ended yesterday; a run on a Wednesday does too
    (the current week is still open).
    """
    as_of = pd.Timestamp(as_of).normalize()
    this_monday = as_of - pd.Timedelta(days=as_of.weekday())
    return this_monday - pd.Timedelta(days=7)


def weekly_series(daily: pd.DataFrame, as_of: pd.Timestamp | str) -> pd.DataFrame:
    """Daily demand per store, day, channel and category -> closed weeks per series, zero-filled.

    ``daily``: store_id, business_date, channel, units_sold, net_sales and optionally region,
    category and lost_units (units = units_sold + lost_units). Every series runs from its
    first week with sales to the last closed week; weeks without a row are real zero-sales
    weeks (the daily fact has no row for them).
    """
    columns = [*SERIES_KEYS, WEEK, "units", "lost_units", "net_sales", "region"]
    frame = daily.copy()
    if "lost_units" not in frame:
        frame["lost_units"] = 0.0
    frame["lost_units"] = frame["lost_units"].fillna(0.0)
    if "category" not in frame:
        frame["category"] = DEFAULT_CATEGORY
    if "region" not in frame:
        frame["region"] = ""
    frame[WEEK] = week_start(frame["business_date"])
    last = last_closed_week(as_of)
    frame = frame[frame[WEEK] <= last]
    weekly = frame.groupby([*SERIES_KEYS, WEEK], as_index=False).agg(
        sold=("units_sold", "sum"),
        lost_units=("lost_units", "sum"),
        net_sales=("net_sales", "sum"),
        region=("region", "last"),
    )
    weekly["units"] = weekly["sold"] + weekly["lost_units"]
    pieces = []
    for keys, group in weekly.groupby(SERIES_KEYS, sort=True):
        weeks = pd.date_range(group[WEEK].min(), last, freq="7D")
        full = group.set_index(WEEK).reindex(weeks)
        full["units"] = full["units"].fillna(0.0)
        full["lost_units"] = full["lost_units"].fillna(0.0)
        full["net_sales"] = full["net_sales"].fillna(0.0)
        full["region"] = full["region"].ffill().bfill()
        for name, value in zip(SERIES_KEYS, keys, strict=True):
            full[name] = value
        full.index.name = WEEK
        pieces.append(full.reset_index())
    if not pieces:
        return pd.DataFrame(columns=columns)
    return pd.concat(pieces, ignore_index=True)[columns]


def build_features(
    series: pd.DataFrame, horizons: list[int], promo: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Feature rows for every origin week and horizon.

    Columns: the series keys, ``origin_week``, ``target_week``, ``horizon``, ``scale``,
    ``target_units`` (NaN while the target week is still in the future), ``benchmark``
    (seasonal naive) and the model inputs in ``FEATURES``.

    ``promo``: optional ``store_id, channel, category, week_start, promo_intensity`` of the
    target week; absent = 0.
    """
    frame = series.sort_values([*SERIES_KEYS, WEEK]).reset_index(drop=True)
    grouped = frame.groupby(SERIES_KEYS, sort=False)["units"]
    base = frame[[*SERIES_KEYS, WEEK]].rename(columns={WEEK: "origin_week"})
    for lag in range(4):
        base[f"units_lag{lag}"] = grouped.shift(lag)
    base["units_mean4"] = grouped.transform(lambda s: s.rolling(4, min_periods=1).mean())
    scale = grouped.transform(lambda s: s.rolling(13, min_periods=1).mean())
    base["scale"] = scale.where(scale > 0, 1.0)
    base["mean4_ly"] = base.groupby(SERIES_KEYS, sort=False)["units_mean4"].shift(LY_WEEKS)
    base["is_online"] = (base["channel"] == "ONLINE").astype(float)

    parts = []
    for horizon in horizons:
        part = base.copy()
        part["horizon"] = float(horizon)
        part["target_week"] = part["origin_week"] + pd.to_timedelta(7 * horizon, unit="D")
        part["target_units"] = grouped.shift(-horizon)
        back = LY_WEEKS - horizon  # rows back from the origin to the target week one year ago
        part["ly_target_units"] = grouped.shift(back)
        part["ly_mean3_units"] = pd.concat(
            [grouped.shift(back - 1), part["ly_target_units"], grouped.shift(back + 1)], axis=1
        ).mean(axis=1, skipna=False)
        parts.append(part)
    out = pd.concat(parts, ignore_index=True)

    for lag in range(4):
        out[f"lag{lag}"] = out[f"units_lag{lag}"] / out["scale"]
    out["mean4"] = out["units_mean4"] / out["scale"]
    out["ly_target"] = out["ly_target_units"] / out["scale"]
    out["ly_mean3"] = out["ly_mean3_units"] / out["scale"]
    out["ly_trend"] = (out["units_mean4"] / out["mean4_ly"].where(out["mean4_ly"] > 0)).clip(0, 4)
    out["week_of_year"] = out["target_week"].dt.isocalendar().week.astype(float)
    out["month"] = out["target_week"].dt.month.astype(float)
    out["promo_intensity"] = 0.0
    if promo is not None and not promo.empty:
        keyed = promo.rename(columns={WEEK: "target_week"})
        out = out.drop(columns="promo_intensity").merge(
            keyed[[*SERIES_KEYS, "target_week", "promo_intensity"]],
            on=[*SERIES_KEYS, "target_week"],
            how="left",
        )
        out["promo_intensity"] = out["promo_intensity"].fillna(0.0)
    # Seasonal naive benchmark: the same week last year, else the recent level (new series).
    benchmark = out["ly_target_units"].where(out["ly_target_units"].notna(), out["units_mean4"])
    out["benchmark"] = benchmark.fillna(0.0)
    keep = list(
        dict.fromkeys(
            [
                *SERIES_KEYS,
                "origin_week",
                "target_week",
                "scale",
                "target_units",
                "benchmark",
                *FEATURES,  # includes horizon
            ]
        )
    )
    return out[keep].replace([np.inf, -np.inf], np.nan).reset_index(drop=True)


def training_rows(features: pd.DataFrame, min_history_weeks: int = 13) -> pd.DataFrame:
    """Rows whose target week is known and whose origin has some history behind it."""
    first = features.groupby(SERIES_KEYS)["origin_week"].transform("min")
    history = (features["origin_week"] - first).dt.days // 7
    rows = features[features["target_units"].notna() & (history >= min_history_weeks)]
    return rows.reset_index(drop=True)


def scoring_rows(features: pd.DataFrame, origin: pd.Timestamp | str) -> pd.DataFrame:
    """The rows of the last closed week: every series for every horizon."""
    rows = features[features["origin_week"] == pd.Timestamp(origin)]
    return rows.reset_index(drop=True)
