"""Seasonal-naive baseline and the primary model (gradient-boosted trees, Poisson loss)."""

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from features import CATEGORICAL, FEATURES

BASELINE_ID, BASELINE_VERSION = "seasonal_naive", "seasonal-naive-7d-1.0.0"
MODEL_ID, MODEL_VERSION = "hgb_poisson", "hgb-poisson-1.0.0"
DEFAULT_SEED = 20241101
MODEL_PARAMS = {"loss": "poisson", "learning_rate": 0.05, "max_iter": 300, "max_leaf_nodes": 31,
                "min_samples_leaf": 40, "l2_regularization": 1.0, "early_stopping": False}


def seasonal_naive(features):
    """Same weekday last week (observed sales); explicit fallbacks for short history:
    last-7-day mean -> last-28-day mean -> 0. Returns (prediction, source label)."""
    pred = features["same_dow_lag_1w"].to_numpy(dtype=float).copy()
    source = np.where(np.isnan(pred), "", "same_dow_lag_1w").astype(object)
    for col in ("mean_7", "mean_28"):
        fill = np.isnan(pred)
        pred[fill] = features.loc[fill, col].to_numpy(dtype=float)
        source[fill & ~np.isnan(pred)] = col
    fill = np.isnan(pred)
    pred[fill], source[fill] = 0.0, "no_history_zero"
    return pred, source


class DemandModel:
    """HistGradientBoostingRegressor with Poisson loss (non-negative counts).
    Missing feature values (short history, no price on stock-out mornings) are
    handled natively: NaN is routed to the side learned during training.
    A feature with NO value in the training rows carries no information and is
    excluded for that fit (recorded in `dropped_features`)."""

    def __init__(self, seed=DEFAULT_SEED, **overrides):
        self.params = {**MODEL_PARAMS, **overrides, "random_state": seed}
        self.used_features, self.dropped_features, self.model = None, None, None

    def fit(self, features, y):
        y = np.asarray(y, dtype=float)
        if np.isnan(y).any() or (y < 0).any():
            raise ValueError("target must be non-negative and complete")
        present = features[FEATURES].notna().any()
        self.used_features = [f for f in FEATURES if present[f]]
        self.dropped_features = [f for f in FEATURES if not present[f]]
        self.model = HistGradientBoostingRegressor(
            categorical_features=[c for c in CATEGORICAL if c in self.used_features] or None, **self.params)
        self.model.fit(features[self.used_features], y)
        return self

    def predict(self, features):
        return np.clip(self.model.predict(features[self.used_features]), 0, None)
