"""Leakage-safe feature construction for product x day demand forecasts.

Forecast semantics
------------------
A forecast is issued at an ORIGIN T = 00:00 of the first forecast day, before
that day begins. It predicts target days D = T + (h - 1), horizon h = 1..7.

Availability rule (from demand_observed known_at)
-------------------------------------------------
An observation row of day d may be used at origin T only if BOTH its
opening.known_at (09:00 of d) and closing.known_at (21:00 of d) are < T.
`check_availability` verifies that every row is fully known before the next
midnight, which makes "use days <= T-1" exactly equivalent to the rule; the
code then only ever reads series shifted by >= 1 day relative to T.
Consequences: no same-day opening price/stock, no same-day closing sales,
stockout or transactions, and nothing from any later day (no future prices,
markdowns or stock) enters a feature.

Inputs are `observed` and `products` only. Latent demand (demand_ground_truth)
is never passed to this module.
"""

import numpy as np
import pandas as pd

MAX_HORIZON = 7
HORIZONS = tuple(range(1, MAX_HORIZON + 1))
DAY = pd.Timedelta(days=1)

ORIGIN_FEATURES = ([f"lag_{k}" for k in range(1, 8)]
                   + ["mean_7", "mean_14", "mean_28", "std_28", "max_28", "stockout_rate_7", "stockout_rate_28",
                      "uncensored_mean_28", "transactions_mean_7", "price_last", "list_price_last",
                      "discount_last", "history_days"])
TARGET_FEATURES = ["same_dow_lag_1w", "same_dow_lag_2w", "same_dow_mean_4w", "horizon",
                   "dow", "month", "day_of_month", "doy_sin", "doy_cos"]
STATIC_FEATURES = ["category_id", "is_perishable", "shelf_life_days", "unit_cost", "unit_weight_kg",
                   "supplier_lead_time_days", "reorder_level"]
FEATURES = ORIGIN_FEATURES + TARGET_FEATURES + STATIC_FEATURES
CATEGORICAL = ["category_id"]
FORBIDDEN_INPUTS = {"latent_demand", "unmet_demand"}      # ground truth: target path only


def check_availability(obs):
    """Every observation of day d must be fully known before d+1 00:00 (the next origin)."""
    nxt = obs["date"] + DAY
    late = obs[(obs["open_known_at"] >= nxt) | (obs["close_known_at"] >= nxt)
               | (obs["open_known_at"] < obs["date"]) | (obs["close_known_at"] < obs["date"])]
    if len(late):
        raise ValueError(f"{len(late)} observations are not known within their own day; "
                         "the day-shift availability rule would not hold")
    bad = set(obs.columns) & FORBIDDEN_INPUTS
    if bad:
        raise ValueError(f"ground-truth columns passed to feature construction: {sorted(bad)}")


def build(obs, products, origins, horizons=HORIZONS):
    """Feature rows for every (product, origin, horizon). Origins are midnights."""
    if max(horizons) > MAX_HORIZON or min(horizons) < 1:
        raise ValueError("horizons must be within 1..7")
    check_availability(obs)
    origins = pd.DatetimeIndex(sorted(set(pd.to_datetime(list(origins)))))
    if (origins != origins.normalize()).any():
        raise ValueError("origins must be midnights (forecast issued before the day begins)")
    frames = []
    for pid, g in obs.groupby("product_id", sort=True):
        g = g.set_index("date").sort_index()
        idx = pd.date_range(min(g.index.min(), origins.min()), max(g.index.max(), origins.max()) + MAX_HORIZON * DAY)
        s = g["fulfilled_qty"].astype(float).reindex(idx)            # NaN = no observation that day
        stock = g["stockout"].astype(float).reindex(idx)
        trans = g["transactions"].astype(float).reindex(idx)
        price = g["price_at_open"].astype(float).reindex(idx)
        lprice = g["list_price_at_open"].astype(float).reindex(idx)
        past = s.shift(1)                                              # row T holds day T-1 (latest usable)
        f = pd.DataFrame(index=idx)
        for k in range(1, 8):
            f[f"lag_{k}"] = s.shift(k)
        for w in (7, 14, 28):
            f[f"mean_{w}"] = past.rolling(w, min_periods=1).mean()
        f["std_28"] = past.rolling(28, min_periods=2).std()
        f["max_28"] = past.rolling(28, min_periods=1).max()
        f["stockout_rate_7"] = stock.shift(1).rolling(7, min_periods=1).mean()
        f["stockout_rate_28"] = stock.shift(1).rolling(28, min_periods=1).mean()
        f["uncensored_mean_28"] = s.where(stock == 0).shift(1).rolling(28, min_periods=1).mean()
        f["transactions_mean_7"] = trans.shift(1).rolling(7, min_periods=1).mean()
        f["price_last"] = price.shift(1)
        f["list_price_last"] = lprice.shift(1)
        f["discount_last"] = 1 - f["price_last"] / f["list_price_last"]
        f["history_days"] = s.notna().astype(float).shift(1, fill_value=0).cumsum()
        f = f.reindex(origins)
        seasonal = {k: s.shift(7 * k) for k in range(1, 5)}            # value at D = s[D - 7k]
        for h in horizons:
            r = f.copy()
            target = origins + (h - 1) * DAY
            for k, ser in seasonal.items():
                vals = ser.reindex(target).to_numpy()
                usable = (target - 7 * k * DAY) <= (origins - DAY)    # D-7k must be <= T-1
                r[f"_sd{k}"] = np.where(usable, vals, np.nan)
            r["same_dow_lag_1w"] = r["_sd1"]
            r["same_dow_lag_2w"] = r["_sd2"]
            r["same_dow_mean_4w"] = r[[f"_sd{k}" for k in range(1, 5)]].mean(axis=1, skipna=True)
            r = r.drop(columns=[f"_sd{k}" for k in range(1, 5)])
            r["horizon"] = h
            r["dow"] = target.day_of_week
            r["month"] = target.month
            r["day_of_month"] = target.day
            doy = target.day_of_year.to_numpy()
            r["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
            r["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
            r["product_id"] = pid
            r["origin"] = origins
            r["target_date"] = target
            frames.append(r.reset_index(drop=True))
    out = pd.concat(frames, ignore_index=True)
    static = products.set_index("product_id")[STATIC_FEATURES].copy()
    static["is_perishable"] = static["is_perishable"].astype(float)
    out = out.join(static.astype(float), on="product_id")
    return out[["product_id", "origin", "target_date"] + FEATURES]
