"""Training, chronological backtest and final 7-day forecast.

Target: demand_ground_truth.latent_demand of the target day. It is joined to
feature rows ONLY here, after feature construction, and is used only as the
training label and evaluation truth. Training on past latent demand is possible
only because the data is synthetic (a real store never observes latent demand).

Backtest (rolling origin, no random splits): the latest `eval_days` days are
held out. Origins start at the first held-out day and step by 7 days; at each
origin T the model is re-fitted on rows whose TARGET date is < T (so every
label and every feature value it learns from was known before T), then
predicts T..T+6. Each held-out day is predicted exactly once.
"""

import numpy as np
import pandas as pd

import features as fx
from metrics import metrics
from models import DemandModel, seasonal_naive

DAY = pd.Timedelta(days=1)
MIN_TRAIN_HISTORY = 7      # training rows need >= 7 observed days before their origin
MIN_FORECAST_HISTORY = 7   # products with less history get no forecast record (listed as ineligible)


def with_target(feat, truth):
    t = truth.rename(columns={"date": "target_date"})[["product_id", "target_date", "latent_demand"]]
    return feat.merge(t, on=["product_id", "target_date"], how="left")


def all_rows(obs, products, truth):
    first, last = obs["date"].min(), obs["date"].max()
    origins = pd.date_range(first + DAY, last + DAY)
    return with_target(fx.build(obs, products, origins), truth), last


def train_set(rows, before):
    tr = rows[(rows["target_date"] < before) & rows["latent_demand"].notna()
              & (rows["history_days"] >= MIN_TRAIN_HISTORY)]
    if tr.empty:
        raise ValueError(f"no training rows before {before.date()}")
    assert tr["target_date"].max() < before and tr["origin"].max() < before
    return tr


def backtest(obs, truth, products, eval_days=90, step=7, seed=None):
    rows, last = all_rows(obs, products, truth)
    eval_start = last - (eval_days - 1) * DAY
    if eval_start - obs["date"].min() < 35 * DAY:
        raise ValueError(f"dataset too short for a {eval_days}-day hold-out")
    preds, splits = [], []
    for origin in pd.date_range(eval_start, last, freq=f"{step}D"):
        tr = train_set(rows, origin)
        model = DemandModel(**({} if seed is None else {"seed": seed})).fit(tr, tr["latent_demand"])
        te = rows[(rows["origin"] == origin) & (rows["target_date"] <= last)].copy()
        te["pred_model"] = model.predict(te)
        te["pred_baseline"], te["baseline_source"] = seasonal_naive(te)
        preds.append(te)
        splits.append({"origin": origin, "train_rows": int(len(tr)), "train_target_max": tr["target_date"].max(),
                       "test_rows": int(len(te)), "test_target_min": te["target_date"].min(),
                       "test_target_max": te["target_date"].max()})
    out = pd.concat(preds, ignore_index=True)
    # evaluation-only context joined AFTER prediction: what was observed on the target day
    ctx = obs.rename(columns={"date": "target_date"})[["product_id", "target_date", "fulfilled_qty", "stockout"]]
    out = out.merge(ctx, on=["product_id", "target_date"], how="left")
    return out, splits, eval_start, last


def evaluate(bt):
    def both(frame):
        return {"model": metrics(frame["latent_demand"], frame["pred_model"]),
                "baseline": metrics(frame["latent_demand"], frame["pred_baseline"])}
    stock = bt["stockout"].fillna(False).astype(bool)
    report = {
        "overall": both(bt),
        "against_observed_fulfilled_sales": {
            "model": metrics(bt["fulfilled_qty"], bt["pred_model"]),
            "baseline": metrics(bt["fulfilled_qty"], bt["pred_baseline"])},
        "stockout_target_days": both(bt[stock]) if stock.any() else None,
        "non_stockout_target_days": both(bt[~stock]),
        "by_horizon": {int(h): both(g) for h, g in bt.groupby("horizon")},
        "by_product": {int(p): both(g) for p, g in bt.groupby("product_id")},
        "baseline_fallbacks": {str(k): int(v) for k, v in bt["baseline_source"].value_counts().items()},
        "stockout_days_in_window": int(stock.sum()),
        "censored_latent_minus_fulfilled": int((bt["latent_demand"] - bt["fulfilled_qty"])[stock].sum()),
    }
    return report


def final_forecast(obs, truth, products, seed=None):
    """Fit on every labelled row, forecast the 7 days after the last observed day."""
    rows, last = all_rows(obs, products, truth)
    origin = last + DAY
    tr = train_set(rows, origin)
    model = DemandModel(**({} if seed is None else {"seed": seed})).fit(tr, tr["latent_demand"])
    fc = fx.build(obs, products, [origin])
    eligible = fc["history_days"] >= MIN_FORECAST_HISTORY
    no_observations = set(products["product_id"].astype(int)) - set(obs["product_id"].astype(int))
    ineligible = sorted({int(p) for p in fc.loc[~eligible, "product_id"]} | no_observations)
    fc = fc[eligible].copy()
    fc["pred_model"] = model.predict(fc) if len(fc) else np.array([])
    fc["pred_baseline"], fc["baseline_source"] = seasonal_naive(fc) if len(fc) else (np.array([]), np.array([]))
    return fc, origin, ineligible, {"train_rows": int(len(tr)), "train_target_max": tr["target_date"].max(),
                                   "dropped_features": model.dropped_features}
