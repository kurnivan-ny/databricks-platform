"""Training, promotion and scoring of the weekly demand model.

The model is one pooled gradient-boosted tree regressor (scikit-learn
``HistGradientBoostingRegressor``, a few hundred small trees: seconds on serverless) that
predicts the *ratio* ``target units / series scale`` from the features in ``features.py``.
Explainable by construction: the seasonal-naive benchmark (same week last year) is one of
its inputs, so the model only learns how far to move away from "like last year" given the
recent trend and the calendar. A model is promoted only when it beats the benchmark on a
time-based holdout (the last weeks, never seen in training).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from forecasting import evaluation
from forecasting.features import FEATURES

PARAMS: dict[str, Any] = {
    "max_iter": 200,
    "learning_rate": 0.05,
    "max_depth": 4,
    "min_samples_leaf": 20,
    "l2_regularization": 1.0,
    "random_state": 42,
}
MAX_RATIO = 5.0  # clip the training target: a promo spike must not dominate the fit


@dataclass
class TrainResult:
    model: Any
    metrics: dict[str, float]
    params: dict[str, Any] = field(default_factory=dict)
    train_rows: int = 0
    holdout_rows: int = 0


def new_model(params: dict[str, Any] | None = None) -> Any:
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(**{**PARAMS, **(params or {})})


def ratio_target(rows: pd.DataFrame) -> pd.Series:
    return (rows["target_units"] / rows["scale"]).clip(0, MAX_RATIO)


def predict_units(model: Any, rows: pd.DataFrame) -> np.ndarray:
    """Forecast units: the predicted ratio (never negative) times the series scale."""
    if rows.empty:
        return np.array([], dtype=float)
    ratio = np.clip(np.asarray(model.predict(rows[FEATURES]), dtype=float), 0.0, None)
    return ratio * rows["scale"].to_numpy(dtype=float)


def split_holdout(rows: pd.DataFrame, holdout_weeks: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Time split: the last ``holdout_weeks`` target weeks are the holdout. Training rows end
    before it (target week <= cutoff), holdout rows start after the cutoff."""
    cutoff = rows["target_week"].max() - pd.Timedelta(days=7 * holdout_weeks)
    train = rows[rows["target_week"] <= cutoff]
    holdout = rows[rows["origin_week"] > cutoff]
    return train.reset_index(drop=True), holdout.reset_index(drop=True)


def train_model(
    rows: pd.DataFrame, holdout_weeks: int = 8, params: dict[str, Any] | None = None
) -> TrainResult:
    """Fit on the early rows, score on the holdout, then refit on every row.

    The metrics describe the holdout fit; the returned model is the refit (it has seen the
    newest weeks, which is what the next forecast needs).
    """
    train, holdout = split_holdout(rows, holdout_weeks)
    if train.empty or holdout.empty:
        raise ValueError("not enough history to train: no rows before or after the holdout cutoff")
    probe = new_model(params).fit(train[FEATURES], ratio_target(train))
    summary = evaluation.summarize(
        holdout["target_units"], predict_units(probe, holdout), holdout["benchmark"]
    )
    final = new_model(params).fit(rows[FEATURES], ratio_target(rows))
    return TrainResult(
        model=final,
        metrics={f"holdout_{k}": v for k, v in summary.items()},
        params={**PARAMS, **(params or {})},
        train_rows=len(train),
        holdout_rows=len(holdout),
    )


def should_promote(metrics: dict[str, float], margin: float = 0.0) -> bool:
    """Promote when the model removes more than ``margin`` of the benchmark's error."""
    value = metrics.get("holdout_improvement_vs_benchmark", float("nan"))
    return bool(not np.isnan(value) and value > margin)


def training_due(
    last_trained_at: datetime | None,
    now: datetime,
    every_weeks: int,
    force: bool = False,
    has_champion: bool = True,
) -> tuple[bool, str]:
    """Whether to train now, and why (the reason goes to the log)."""
    if force:
        return True, "forced (full_refresh=true)"
    if not has_champion:
        return True, "no champion model yet"
    if last_trained_at is None:
        return True, "no earlier training run recorded"
    age_days = (now - last_trained_at).days
    if age_days >= 7 * every_weeks:
        return True, f"last training {age_days} days ago (every {every_weeks} weeks)"
    return False, f"last training {age_days} days ago, next after {7 * every_weeks} days"


def seasonal_naive(rows: pd.DataFrame) -> np.ndarray:
    """The benchmark forecast: same week last year (recent level for new series)."""
    return rows["benchmark"].to_numpy(dtype=float)
