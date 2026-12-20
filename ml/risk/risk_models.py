"""Baseline (category prior) and primary classifier (gradient-boosted trees)."""

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

from risk_features import CATEGORICAL, FEATURES

BASELINE_ID, BASELINE_VERSION = "category_prior", "category-prior-1.0.0"
MODEL_ID, MODEL_VERSION = "hgb_classifier", "hgb-unsold-risk-1.0.0"     # evaluation (out-of-time) model
# Open-batch scoring model. 1.0.1: training labels must be resolved before the CALENDAR DAY of the
# earliest open-batch prediction (1.0.0 compared date-only outcome_date with the 08:55 timestamp and
# admitted 5 same-day outcomes). Same algorithm and parameters as MODEL_VERSION.
OPEN_SCORING_VERSION = "hgb-unsold-risk-1.0.1"
LABEL_CUTOFF_RULE = "outcome_date < normalize(earliest prediction_at)"
DEFAULT_SEED = 20241101
MODEL_PARAMS = {"learning_rate": 0.05, "max_iter": 200, "max_leaf_nodes": 15, "min_samples_leaf": 20,
                "l2_regularization": 1.0, "early_stopping": False, "class_weight": "balanced"}


class CategoryPrior:
    """Transparent baseline: P(unsold) = unsold rate of the batch's category in the TRAINING
    partition (global training rate for unseen categories)."""

    def fit(self, frame, y):
        y = pd.Series(np.asarray(y, dtype=float), index=frame.index)
        self.global_rate = float(y.mean())
        self.rates = y.groupby(frame["category_id"]).mean().to_dict()
        return self

    def predict_proba(self, frame):
        return frame["category_id"].map(self.rates).fillna(self.global_rate).to_numpy(dtype=float)


class RiskModel:
    """HistGradientBoostingClassifier. Class imbalance: class_weight='balanced', i.e. sample
    weights computed from the labels of the data passed to fit() only (the training
    partition). No resampling. Features with no value in the training rows are excluded
    for that fit; other NaN values are handled natively."""

    def __init__(self, seed=DEFAULT_SEED, **overrides):
        self.params = {**MODEL_PARAMS, **overrides, "random_state": seed}
        self.model = None

    def fit(self, frame, y):
        y = np.asarray(y, dtype=int)
        if set(np.unique(y)) - {0, 1}:
            raise ValueError("labels must be 0/1")
        present = frame[FEATURES].notna().any()
        self.used_features = [f for f in FEATURES if present[f]]
        self.dropped_features = [f for f in FEATURES if not present[f]]
        self.model = HistGradientBoostingClassifier(
            categorical_features=[c for c in CATEGORICAL if c in self.used_features] or None, **self.params)
        self.model.fit(frame[self.used_features], y)
        self.train_class_counts = {int(k): int(v) for k, v in zip(*np.unique(y, return_counts=True))}
        return self

    def predict_proba(self, frame):
        return self.model.predict_proba(frame[self.used_features])[:, 1]
