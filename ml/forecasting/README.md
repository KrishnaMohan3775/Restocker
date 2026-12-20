# Product-level demand forecasting (Phase 4D.1), synthetic data only

> **Every result here comes from synthetic data.** The target is the
> generator's *latent* demand, which is observable only because the data is
> synthetic. Nothing here has been validated on real retail data.

## Run

```bash
# repository root, backend virtualenv; the ETL target must be an ETL 1.1.0 dataset
backend/.venv/Scripts/python.exe -I ml/forecasting/run_forecast.py --etl-target restocker_test_etl_4d1 \
        [--forecast-db restocker_synthetic_forecasts] [--eval-days 90] [--seed 20241101]
backend/.venv/Scripts/python.exe -I tests/forecasting/test_forecasting.py restocker_test_fc_<new_name>
```

| Module | Role |
|---|---|
| `dataset.py` | reads through `etl/reader.py`; **refuses** anything that is not a safe 1.1.0 dataset (the legacy `restocker_synthetic_analytics` is refused); returns `observed`, `truth` and `products` separately |
| `features.py` | leakage-safe features; it never receives `truth` |
| `models.py` | seasonal-naive baseline; `HistGradientBoostingRegressor` (Poisson loss, fixed seed) |
| `pipeline.py` | joins the target after building features; rolling-origin backtest; final 7-day forecast |
| `metrics.py` | MAE, RMSE, WAPE (`None` when there is no demand), bias |
| `store.py` | MongoDB persistence with an owner marker, deterministic ids, a unique key and re-run verification |
| `run_forecast.py` | CLI and orchestration |

## Target and inputs

| Role | Source | Notes |
|---|---|---|
| **Target** | `demand_ground_truth.latent_demand` (evaluation_only) | joined **after** features are built; used only as the label and for evaluation |
| Inputs | `demand_observed` (point_in_time): `closing.fulfilled_qty`, `closing.stockout`, `closing.transactions`, `opening.price_at_open`, `opening.list_price_at_open` | only days that are fully known before the forecast origin |
| Inputs | `products` (reference): category, perishability, shelf life, unit cost and weight, supplier lead time, reorder level | static attributes; the final price is in `product_final_state` and is **not** used |

Observed sales are not demand. On stock-out days `fulfilled_qty` is censored
below latent demand. The features include stock-out rates and an uncensored
28-day mean, so the model can learn this.

## Forecast semantics and leakage rules

* **Origin T** is 00:00 of the first forecast day, so the forecast is issued
  **before that day begins**. Target days are D = T + (h − 1), for h = 1..7.
* An observation of day d is usable only when both `opening.known_at`
  (09:00) and `closing.known_at` (21:00) are earlier than T.
  `check_availability()` proves every row is known within its own day, and
  every feature reads series shifted by at least one day.
  * Excluded as a result: same-day opening stock or price, same-day closing
    sales, stock-out or transactions, and any later day.
  * Never read at all: future prices, final batch state, final product
    price, donations and outcomes.
* Same-weekday lags use D − 7k, and only when D − 7k ≤ T − 1.
* `build()` raises an error if it receives ground-truth columns, rows known
  later than their own day, or an origin that is not a midnight.

## Features (35)

* **Lags:** `lag_1`..`lag_7`.
* **Rolling over past days:** `mean_7`, `mean_14`, `mean_28`, `std_28`,
  `max_28`, `stockout_rate_7`, `stockout_rate_28`, `uncensored_mean_28`,
  `transactions_mean_7`.
* **Prices:** `price_last`, `list_price_last`, `discount_last` (the opening
  values of T − 1).
* **History:** `history_days`.
* **Same weekday:** `same_dow_lag_1w`, `same_dow_lag_2w`, `same_dow_mean_4w`.
* **Calendar of D:** `horizon`, `dow`, `month`, `day_of_month`, `doy_sin`,
  `doy_cos`.
* **Static product attributes:** the 7 listed above (`category_id` is
  categorical).

**Missing values:** NaN is passed to the model, which handles it natively.
A feature with no value in the whole training set is dropped for that fit
and recorded. The baseline falls back explicitly:
`same_dow_lag_1w` → `mean_7` → `mean_28` → 0.

**Limited history:** training rows need at least 7 observed days before their
origin. Products with fewer than 7 observed days at the forecast origin get
no forecast and are listed in `forecast_runs.ineligible_products`.

## Evaluation

* **Rolling-origin backtest:** the latest 90 days are held out. Origins start
  at the first held-out day and step by 7 days. At each origin T the model is
  re-fitted on rows whose target date is < T, then predicts T..T+6. Each
  held-out product-day is predicted once. There is no random splitting.
* **Training labels are past latent demand.** This is possible only with
  synthetic data; a real store never observes latent demand.

## Persistence (`restocker_synthetic_forecasts`)

| Collection | Contents |
|---|---|
| `fc_state` | owner marker |
| `forecast_runs` | config, dataset provenance, RUNNING → COMPLETE |
| `demand_forecasts` | one record per run, product, date and model (`hgb_poisson` and `seasonal_naive`) |
| `forecast_evaluations` | backtest metrics: overall, by stock-out vs non-stock-out day, by horizon, by product |

* `forecast_run_id` is a hash of the dataset run and hash, model and baseline
  versions, config, origin and feature list.
* Record `_id` is `<run>:<product>:<date>:<model>`, with a unique index on
  the same four fields.
* Writes are insert-if-absent. A re-run creates no duplicates, keeps the
  original `generated_at`, and fails if any re-computed value differs.
* Every record carries `synthetic: true`, the dataset run and hash, and the
  generator provenance.
