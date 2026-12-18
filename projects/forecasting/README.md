# forecasting project

**How many units will each store sell in the next weeks, and how good was last week's
forecast?** A weekly demand forecast per store, channel and category, with its accuracy measured against
what was sold and against a simple benchmark.

![Weekly forecasting loop](../../docs/diagrams/forecasting-loop.svg)

## Quick start

```bash
bash scripts/bundle.sh forecasting dev validate     # read-only check
bash scripts/bundle.sh forecasting dev deploy       # job, 2 metric views, dashboard
RUN_JOB=forecasting_weekly bash scripts/bundle.sh forecasting dev run
bash scripts/bundle.sh forecasting dev verify       # every dashboard query
.venv/Scripts/python -m pytest projects/forecasting # no Spark, no MLflow server needed
```

Run `core` and `sales` first: the project reads only `gold.fct_sales_store_day` and
`gold.dim_store`. CI does not run this weekly job (the shared runner looks for `<project>_daily`);
run it by hand as above. `full_refresh=true` forces a training run.

## What runs

**Job `forecasting_weekly`**: Mondays 08:00 UTC, after the `retail_daily` batch has loaded Sunday
(paused in DEV). Failures email the deploying user.

`build_features` → `train` (only when due) → `score` → `evaluate` → `data_quality` +
`publish_metric_views` → `quality_checks`

| Task | What it does |
|---|---|
| `build_features` | Weekly demand (units sold + lost units) and net sales per store, channel and category (Monday to Sunday, only weeks that are over, zero-filled) into `silver.forecasting_series_week` |
| `train` | Trains when there is no champion, the last training is 4 weeks old, or `full_refresh=true`. Fits on the early weeks, measures on the last 8 (holdout), refits on everything, logs to MLflow and registers `<catalog>.gold.forecast_weekly_demand`. Alias `champion` moves to the new version **only if it beats the seasonal-naive benchmark on the holdout**. One row per run in `silver.forecasting_training_runs` |
| `score` | Forecasts the next 4 weeks with `models:/...@champion`; without a champion the forecast is the benchmark and `forecast_method = seasonal_naive`. Appends to `gold.fct_forecasting_week` (one block per run) |
| `evaluate` | Rebuilds `gold.fct_forecasting_accuracy_week`: each closed week against the forecast made before it, for every horizon |
| `data_quality` / `quality_checks` | DQX rules (`src/quality/dq_checks.yml`) and reconciliation checks: forecast not empty and not negative, every series covered, accuracy reaches the last closed week, series equal gold sales |

Settings (horizon, retrain cadence, holdout, backtest, promotion margin) are in `src/config.yml`.

## Model

* **Grain:** store × channel (`STORE` / `ONLINE`) × product category × week, 1 to 4 weeks ahead.
  Online orders are booked to the fulfilling store, so they are their own series. The category
  comes from `dim_product` (current row; `Unknown` when missing); weeks start on Monday.
* **Target = demand:** units sold (`fct_sales_product_day.units_sold`) plus lost units
  (`fct_inventory_loss_day.lost_units`, stockouts). Lost units exist for the `STORE` channel
  only, so `ONLINE` demand = units sold. Sales are censored when a shelf is empty; training on
  demand keeps stockouts from teaching the model that demand was low. Actuals in the accuracy
  table use the same definition (`silver.forecasting_series_week.units`, with `lost_units` shown
  next to it), so forecast and actual are always compared like for like. Net sales stay sales.
* **Model:** one pooled scikit-learn `HistGradientBoostingRegressor` (200 small trees, seconds on
  serverless). It predicts the ratio *units ÷ the series' 13-week average*, so large and small
  stores share one model. Inputs: the last 4 weeks, the same week last year (and its neighbours),
  the year-on-year trend, week of year, month, horizon, channel and `promo_intensity` (0 until
  merchandising publishes it). There is no holiday calendar in `dim_date` yet.
* **Benchmark:** seasonal naive: units of the same week last year (the recent average for series
  younger than a year). Every forecast row carries it, and the dashboard shows the model's gain:
  `1 − model error ÷ benchmark error`.
* **Retrain cadence:** scoring runs every week, training every 4 weeks (or when there is no
  champion). Change `retrain_every_weeks` to train weekly.

## How to read accuracy

| KPI | Meaning |
|---|---|
| Forecast error (`forecast_mape`) | weighted MAPE: Σ\|actual − forecast\| ÷ Σ actual. Lower is better, placeholder target 25 % |
| Forecast accuracy | 1 − forecast error (target 75 %) |
| Forecast bias | (Σ forecast − Σ actual) ÷ Σ actual. Positive = too high (stock builds up), negative = too low (stock-outs) |
| Benchmark error, gain vs benchmark | the same error for last year's number; gain > 0 means the model is worth having |
| Forecast value added (`forecast_value_added`, `fva_pct`) | benchmark error − model error in WAPE points (FVA % = that ÷ benchmark error). Negative = the model is worse than last year's number |
| Tracking signal (`tracking_signal`) | per series and horizon: cumulative (forecast − actual) ÷ mean absolute error, from the 4th week. Beyond ±4 the series is biased (`is_biased`); `biased_share` is the share of series-weeks flagged |
| Service level (`service_level`) | share of series-weeks where actual units ≤ forecast. A forecast-based proxy: stock on hand is not compared, so read it with the bias. `covered_demand_pct` = Σ min(actual, forecast) ÷ Σ actual |

* A week is forecast once per horizon, so **pick one horizon** when adding up units (the dashboard
  starts at `+1 wk`); the ratio KPIs are right at any mix.
* Accuracy is **as-of**: `fct_forecasting_week` keeps every run, and each closed week is compared
  with the forecast made `horizon` weeks before it. The first run also writes a seasonal-naive
  **backtest** as of each of the last `backtest_weeks` (8) weeks, so accuracy shows at once
  (method `seasonal_naive`, run id `<run>-backtest`); model accuracy follows week by week.
  The model is not backtested: the champion was fitted on those weeks.
* **Replenishment vs forecast (phase 13.6):** the accuracy table also holds, on `STORE` rows, the
  units the DC shipped to the store for the category in the week
  (`gold.fct_scm_replenishment_week`, read when the table exists, so scm must have run) next to the
  store's `STORE` + `ONLINE` forecast. The measures `replenishment_accuracy` and
  `replenishment_bias` compare them; product grain is not available. Weeks outside the scm
  history stay empty, weeks inside it with no shipment count as 0.
* Weeks with zero actual units count in the weighted error but have no percentage error
  (`mean_ape` skips them).

## Gold, semantic, dashboard

| Object | Content |
|---|---|
| `gold.fct_forecasting_week` | store, channel, category, as-of week, target week, horizon, forecast units and net sales, benchmark units, model version and method, `is_latest_run` |
| `gold.fct_forecasting_accuracy_week` | the same keys with actual, forecast, benchmark, absolute error, signed error, % error |
| `semantic.forecast_accuracy_metrics` | KPIs above by store, channel, region, week, month and horizon (star: fact + `dim_store`) |
| `semantic.forecast_outlook_metrics` | forecast units and net sales for the next weeks, next to last year |
| Dashboard *Demand Forecast* | Overview (accuracy, trend, by horizon, by store), Next weeks, About, Filters |

Region (`row_scope = region`) is tagged on both facts; there is no cost column.

## If MLflow or the Unity Catalog registry is unavailable

The registry is the one part not proven on Free Edition (it needs a DEV run). The job degrades
instead of failing: `train` logs a warning, still records the run in `forecasting_training_runs`
with `registry_status = unavailable: ...`, and `score` finds no champion and publishes the
seasonal-naive benchmark with `forecast_method = seasonal_naive`. The dashboard About page and the
Method filter show it. Deleting the alias or the model has the same effect.

The experiment's parent folder (`/Shared/databricks-platform/<catalog>`) is created by `train`
before `set_experiment`, which does not create folders (the first DEV run fell back for that reason).

## How other phases plug in

* **Merchandising** (`fct_merch_promo_product_day.forecast_baseline_units`): read
  `fct_forecasting_week` where `is_latest_run`, or the as-of row of the week before the promotion.
  The forecast is per store, channel and category, so allocate it to products by each product's
  share of the category's units in the store over the previous 13 weeks. In return, pass the
  promotion to `build_features(..., promo=)` as `promo_intensity` (store, channel, category, week
  start, 0 to 1) so the baseline is not inflated by past promotions.
Assumptions to confirm: weeks start on Monday; `ONLINE` is a separate series per store; the 25 %
and 75 % targets are placeholders; `/Shared/databricks-platform/<catalog>/forecasting` is the
MLflow experiment path.
