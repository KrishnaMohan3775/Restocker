"""Point-forecast metrics. WAPE = sum|y - yhat| / sum|y|; undefined (None) when sum|y| == 0."""

import numpy as np


def metrics(y, yhat):
    y, yhat = np.asarray(y, dtype=float), np.asarray(yhat, dtype=float)
    if y.shape != yhat.shape or not len(y):
        raise ValueError("y and yhat must be non-empty and the same shape")
    if np.isnan(y).any() or np.isnan(yhat).any():
        raise ValueError("NaN in y or yhat")
    err = yhat - y
    denom = np.abs(y).sum()
    return {"n": int(len(y)), "mae": float(np.abs(err).mean()), "rmse": float(np.sqrt((err ** 2).mean())),
            "wape": None if denom == 0 else float(np.abs(err).sum() / denom),   # zero demand: undefined, not 0/inf
            "bias": float(err.mean()), "actual_total": float(y.sum()), "predicted_total": float(yhat.sum())}
