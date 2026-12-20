"""Classification metrics. Undefined values are None (never silently 0)."""

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score


def confusion(y, pred):
    y, pred = np.asarray(y, dtype=int), np.asarray(pred, dtype=int)
    return {"tp": int(((y == 1) & (pred == 1)).sum()), "fp": int(((y == 0) & (pred == 1)).sum()),
            "tn": int(((y == 0) & (pred == 0)).sum()), "fn": int(((y == 1) & (pred == 0)).sum())}


def classification_metrics(y, p, threshold):
    y, p = np.asarray(y, dtype=int), np.asarray(p, dtype=float)
    if not len(y) or y.shape != p.shape or np.isnan(p).any():
        raise ValueError("y and p must be non-empty, same shape, no NaN")
    if ((p < 0) | (p > 1)).any():
        raise ValueError("probabilities must be within [0, 1]")
    cm = confusion(y, p >= threshold)
    pos, both = int(y.sum()), len(set(y.tolist())) == 2
    precision = cm["tp"] / (cm["tp"] + cm["fp"]) if cm["tp"] + cm["fp"] else None
    recall = cm["tp"] / pos if pos else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall else (0.0 if pos else None)
    return {"n": int(len(y)), "positives": pos, "base_rate": float(y.mean()), "threshold": float(threshold),
            "confusion": cm, "precision": precision, "recall": recall, "f1": f1,
            "roc_auc": float(roc_auc_score(y, p)) if both else None,        # undefined with one class
            "pr_auc": float(average_precision_score(y, p)) if pos else None,  # average precision
            "brier": float(np.mean((p - y) ** 2)), "accuracy": float(((p >= threshold) == y).mean())}


def best_f1_threshold(y, p):
    """Threshold maximising F1 on a validation set (ties: the higher threshold). None if no positives."""
    y, p = np.asarray(y, dtype=int), np.asarray(p, dtype=float)
    if not y.sum():
        return None
    best = (-1.0, None)
    for t in sorted(set(p.tolist()), reverse=True):
        m = classification_metrics(y, p, t)
        if (m["f1"] or 0) > best[0]:
            best = (m["f1"] or 0, t)
    return best[1]
