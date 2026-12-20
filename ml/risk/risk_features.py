"""Point-in-time features for batch-level unsold risk.

Prediction timestamp
--------------------
t = 08:55 on the batch's received_date: the receipt-day snapshot time, after
the 07:00 delivery and the 08:00 markdown run, before the store opens at 09:00
(synthetic/README.md daily timeline). One prediction per batch.

Availability rules (enforced per batch, audited in column `info_max_at`)
------------------------------------------------------------------------
* batch attributes (qty_received, original_price, expiry): fixed at receipt <= t
* own and same-product snapshots: only rows with state_at <= t (the 08:55 state of the receipt day)
* product markdown history: price_changes with changed_at < t
* demand history: Phase 4D features.build at origin = received_date 00:00, i.e. only days
  whose opening/closing are known before that midnight (days <= received_date - 1)
* product attributes: static reference data
Never used: snapshot risk.score (07:45 heuristic that drives the simulated markdowns and
donations), final batch state, outcomes/labels, later snapshots, sales, markdowns or
donations, latent demand.
"""

import sys
from datetime import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml" / "forecasting"))
import features as fc_features  # noqa: E402  (Phase 4D leakage-safe demand features)

PREDICTION_TIME = time(8, 55)
DAY = pd.Timedelta(days=1)
DEMAND_COLS = ["mean_7", "mean_28", "std_28", "stockout_rate_28", "uncensored_mean_28", "same_dow_mean_4w",
               "history_days", "list_price_last"]
FEATURES = (["category_id", "shelf_life_days", "unit_cost", "unit_weight_kg", "supplier_lead_time_days",
             "reorder_level", "qty_received", "original_price", "price_at_prediction", "discount_at_prediction",
             "price_to_cost", "qty_available_at_prediction", "competing_qty_total", "competing_qty_ahead",
             "competing_batches", "product_markdowns_28d", "product_markdown_mean_pct_28d",
             "days_since_product_markdown", "expected_demand_over_shelf_life", "cover_ratio",
             "receipt_dow", "receipt_month"] + [f"d_{c}" for c in DEMAND_COLS])
CATEGORICAL = ["category_id"]
FORBIDDEN = {"risk_score", "score", "unsold_risk_label", "waste_label", "outcome", "outcome_date", "qty_sold",
             "qty_donated", "qty_expired_unsold", "qty_not_sold", "status_final", "qty_remaining_end",
             "latent_demand", "unmet_demand"}


def prediction_at(received_date):
    return pd.to_datetime(received_date).dt.normalize() + pd.Timedelta(hours=PREDICTION_TIME.hour,
                                                                      minutes=PREDICTION_TIME.minute)


def build(inputs, batch_ids=None):
    """One feature row per batch (perishable batches with a receipt-day snapshot)."""
    for frame in (inputs.batches, inputs.snapshots, inputs.price_changes):
        bad = set(frame.columns) & FORBIDDEN
        if bad:
            raise ValueError(f"forbidden columns passed to risk features: {sorted(bad)}")
    b = inputs.batches[inputs.batches["is_perishable"].astype(bool)].copy()
    if batch_ids is not None:
        b = b[b["batch_id"].isin(set(batch_ids))]
    b["prediction_at"] = prediction_at(b["received_date"])
    b["shelf_life_days"] = (b["expiry_date"] - b["received_date"]).dt.days.astype(float)

    # snapshots at or before t on the receipt day (state_at <= t)
    s = inputs.snapshots
    s = s[s["state_at"] == s["snapshot_date"] + pd.Timedelta(hours=8, minutes=55)]
    own = b[["batch_id", "prediction_at"]].merge(s, on="batch_id")
    own = own[own["state_at"] <= own["prediction_at"]].sort_values("state_at").groupby("batch_id").last()
    b = b.join(own[["current_price", "qty_available", "state_at"]].rename(
        columns={"current_price": "price_at_prediction", "qty_available": "qty_available_at_prediction",
                 "state_at": "own_state_at"}), on="batch_id")
    b = b[b["own_state_at"] == b["prediction_at"]]                     # receipt-day snapshot must exist
    comp = b[["batch_id", "product_id", "prediction_at", "expiry_date"]].merge(
        s[["batch_id", "product_id", "state_at", "expiry_date", "qty_available"]].rename(
            columns={"batch_id": "other_id", "expiry_date": "other_expiry"}), on="product_id")
    comp = comp[(comp["other_id"] != comp["batch_id"]) & (comp["state_at"] == comp["prediction_at"])]
    comp["ahead"] = np.where(comp["other_expiry"] <= comp["expiry_date"], comp["qty_available"], 0)
    agg = comp.groupby("batch_id").agg(competing_qty_total=("qty_available", "sum"),
                                       competing_qty_ahead=("ahead", "sum"), competing_batches=("other_id", "count"),
                                       comp_state_at=("state_at", "max"))
    b = b.join(agg, on="batch_id")
    for col in ("competing_qty_total", "competing_qty_ahead", "competing_batches"):
        b[col] = b[col].fillna(0.0)                                      # no other stock on hand = 0 (observed)

    # product markdown history strictly before t
    pc = b[["batch_id", "product_id", "prediction_at"]].merge(
        inputs.price_changes[["product_id", "changed_at", "discount_percent"]], on="product_id")
    pc = pc[pc["changed_at"] < pc["prediction_at"]]
    last_md = pc.groupby("batch_id")["changed_at"].max()
    recent = pc[pc["changed_at"] >= pc["prediction_at"] - 28 * DAY]
    b = b.join(recent.groupby("batch_id").agg(product_markdowns_28d=("discount_percent", "size"),
                                              product_markdown_mean_pct_28d=("discount_percent", "mean")), on="batch_id")
    b["product_markdowns_28d"] = b["product_markdowns_28d"].fillna(0.0)
    b = b.join(last_md.rename("last_markdown_at"), on="batch_id")
    b["days_since_product_markdown"] = (b["prediction_at"] - b["last_markdown_at"]).dt.total_seconds() / 86400

    # demand history (Phase 4D, origin = receipt midnight, horizon 1)
    origins = sorted(b["received_date"].unique())
    dem = fc_features.build(inputs.observed, inputs.products, origins, horizons=(1,))
    dem = dem.rename(columns={c: f"d_{c}" for c in DEMAND_COLS})[["product_id", "origin"] + [f"d_{c}" for c in DEMAND_COLS]]
    b = b.merge(dem, left_on=["product_id", "received_date"], right_on=["product_id", "origin"], how="left")

    stat = inputs.products.set_index("product_id")[["unit_cost", "unit_weight_kg", "supplier_lead_time_days",
                                                     "reorder_level"]].astype(float)
    b = b.join(stat, on="product_id")
    b["discount_at_prediction"] = 1 - b["price_at_prediction"] / b["original_price"]
    b["price_to_cost"] = b["price_at_prediction"] / b["unit_cost"]
    rate = b["d_uncensored_mean_28"].fillna(b["d_mean_28"])
    b["expected_demand_over_shelf_life"] = rate * b["shelf_life_days"]
    stock = b["qty_received"] + b["competing_qty_ahead"]
    b["cover_ratio"] = np.where(b["expected_demand_over_shelf_life"] > 0,
                                stock / b["expected_demand_over_shelf_life"], np.nan)   # unknown/zero demand: NaN
    b["receipt_dow"] = b["received_date"].dt.day_of_week
    b["receipt_month"] = b["received_date"].dt.month
    # audit: latest information time per row (never later than t)
    demand_known = b["received_date"] - DAY + pd.Timedelta(hours=21)
    b["info_max_at"] = pd.concat([b["own_state_at"], b["comp_state_at"], b["last_markdown_at"], demand_known],
                                 axis=1).max(axis=1)
    if (b["info_max_at"] > b["prediction_at"]).any():
        raise AssertionError("a feature uses information recorded after the prediction timestamp")
    out = b[["batch_id", "product_id", "received_date", "prediction_at", "info_max_at"] + FEATURES].copy()
    out[FEATURES] = out[FEATURES].astype(float)
    return out.sort_values("batch_id").reset_index(drop=True)
