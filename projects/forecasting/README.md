# forecasting project

**How many units will each store sell in the next weeks, and how good was last week's forecast?** A weekly
demand forecast per store, channel and category, with its accuracy measured against actuals and a seasonal-naive
benchmark. Dashboard: **Demand Forecast**.

![Weekly forecasting loop](../../docs/diagrams/forecasting-loop.svg)

## Quick start

```bash
bash scripts/bundle.sh forecasting dev validate
bash scripts/bundle.sh forecasting dev deploy
RUN_JOB=forecasting_weekly bash scripts/bundle.sh forecasting dev run
bash scripts/bundle.sh forecasting dev verify
.venv/Scripts/python -m pytest projects/forecasting      # no Spark or MLflow server needed
```

Needs `core`, `sales`, `inventory` and `scm` first (gold only). `full_refresh=true` forces a training run.

## Sources

No Neon source. It reads `gold.fct_sales_product_day`, `gold.fct_sales_store_day`, `gold.fct_inventory_loss_day`, `gold.fct_scm_replenishment_week` and `gold.dim_*`.

## Gold tables and metric views

| Object | Content |
|---|---|
| `gold.fct_forecasting_week` | store, channel, category, as-of week, target week, horizon: forecast units and net sales, benchmark, model version and method, `is_latest_run` |
| `gold.fct_forecasting_accuracy_week` | the same keys with actual, forecast, benchmark, errors, tracking signal, `is_biased`; replenishment shipped on `STORE` rows |
| `semantic.forecast_accuracy_metrics` | accuracy KPIs by store, channel, region, week, month, horizon |
| `semantic.forecast_outlook_metrics` | forecast units and net sales for the next weeks next to last year |

Silver: `forecasting_series_week`, `forecasting_training_runs`. Registered model: `<catalog>.gold.forecast_weekly_demand`
(alias `champion`). Formulas: [KPI definitions](../../docs/kpi-definitions.md#forecast-kpis-forecasting-project).

## Dashboard *Demand Forecast*

| Page | Shows |
|---|---|
| Overview | error (MAPE), accuracy, bias, forecast units and net sales, trend, by horizon and store |
| Forecast quality | forecast value added vs benchmark, biased series-weeks, bias, service level, demand covered |
| Next weeks | forecast units and net sales for weeks +1 to +4 |
| About | method (model or seasonal naive), freshness, KPI formulas, owner |

Filters: month, region, store, channel, horizon (default one week ahead), run (default latest).

## How it runs

Job `forecasting_weekly`, Mondays 08:00 UTC (paused in DEV; not part of `retail_daily`; CI does not run it). Failures email the deploying user.

`build_features` → `train` (only when due) → `score` → `evaluate` → `data_quality` + `publish_metric_views` → `quality_checks`

| Task | What it does |
|---|---|
| `build_features` | weekly demand (units sold + lost units) and net sales per store, channel, category (Monday to Sunday, closed weeks) into `silver.forecasting_series_week` |
| `train` | trains when there is no champion, the last training is 4 weeks old, or `full_refresh=true`; fits on early weeks, measures on the last 8 (holdout), logs to MLflow, registers the model. `champion` moves **only if it beats the seasonal-naive benchmark** on the holdout |
| `score` | forecasts the next 4 weeks with `@champion`; without one the forecast is the benchmark (`forecast_method = seasonal_naive`) |
| `evaluate` | rebuilds the accuracy table: each closed week against the forecast made before it, per horizon |
| `data_quality` / `quality_checks` | DQX rules; forecast not empty or negative, every series covered, accuracy reaches the last closed week, series equal gold sales |

Settings (horizon, retrain cadence, holdout, backtest, promotion margin): `src/config.yml`.

## Model

* **Grain:** store x channel (`STORE` / `ONLINE`) x product category x week, 1 to 4 weeks ahead.
* **Target = demand** = units sold + lost units (stockouts; stores only). Training on demand keeps stockouts from teaching the model that demand was low. Actuals use the same definition.
* **Model:** one pooled `HistGradientBoostingRegressor` predicting units / the series' 13-week average. Inputs: last 4 weeks, same week last year, trend, week of year, month, horizon, channel, `promo_intensity` (0 until merchandising supplies it). No holiday calendar yet.
* **Benchmark:** units of the same week last year (recent average for series younger than a year).
* Accuracy is **as-of**: each closed week is compared with the forecast made `horizon` weeks before. The first run also writes a seasonal-naive backtest of the last 8 weeks. A week is forecast once per horizon, so pick one horizon when adding units.
* Targets are placeholders (error 25 %, accuracy 75 %). If MLflow or the registry is unavailable the job degrades to the benchmark and records `registry_status = unavailable` instead of failing.

## Access (PROD)

`region` is tagged on both facts; there is no cost column. Grants: [runbook](../../docs/runbook.md#grant-or-revoke-data-access).
