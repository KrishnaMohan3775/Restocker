"""Eligibility, chronological split, evaluation and scoring for batch unsold risk.

Target (synthetic/outcomes.py, unchanged): batch_outcomes.labels.unsold_risk_label,
1 if qty_not_sold = qty_received - qty_sold > 0 (donated units count as not sold;
this is NOT the waste label). Defined for perishable, final batches only.

Eligible (labelled) population: perishable, final batches whose expiry_date is on
or before the last simulated day. A final batch expiring AFTER the end is final
only because it already sold out, so it is always 0; including those would bias
the newest data towards "sold" (outcome-dependent selection) and they are excluded.

Chronological split on the prediction date (received_date 08:55):
  test       = eligible batches with prediction date in the last `test_days` days
  train pool = eligible batches whose OUTCOME (label) was known before the first
               test prediction (outcome_date < test_start); a batch received before
               test_start but resolved later is not usable at that time and is dropped
  validation = within the train pool: prediction date in the `val_days` before
               test_start; fitted on batches with outcome_date < val_start; used only
               to choose the decision threshold
"""

import numpy as np
import pandas as pd

import risk_features as rf
from risk_metrics import best_f1_threshold, classification_metrics
from risk_models import CategoryPrior, RiskModel

DAY = pd.Timedelta(days=1)


def eligible_labels(labels, end_date):
    lab = labels[labels["is_perishable"].astype(bool) & labels["is_final"].astype(bool)
                 & labels["unsold_risk_label"].notna() & (labels["expiry_date"] <= end_date)].copy()
    lab["y"] = lab["unsold_risk_label"].astype(int)
    return lab[["batch_id", "y", "outcome_date", "waste_label", "qty_donated"]]


def split(feat, lab, end_date, test_days=90, val_days=90):
    d = feat.merge(lab, on="batch_id", how="inner")
    test_start = end_date.normalize() - (test_days - 1) * DAY
    val_start = test_start - val_days * DAY
    test = d[d["prediction_at"] >= test_start]
    pool = d[(d["prediction_at"] < test_start) & (d["outcome_date"] < test_start)]
    fit = pool[pool["outcome_date"] < val_start]
    val = pool[pool["prediction_at"] >= val_start]
    excluded = d[(d["prediction_at"] < test_start) & (d["outcome_date"] >= test_start)]
    assert pool["outcome_date"].max() < test["prediction_at"].min()
    return {"fit": fit, "val": val, "pool": pool, "test": test, "excluded_unresolved": excluded,
            "test_start": test_start, "val_start": val_start}


def evaluate(feat, lab, end_date, seed=None, test_days=90, val_days=90):
    sp = split(feat, lab, end_date, test_days, val_days)
    kw = {} if seed is None else {"seed": seed}
    # threshold selection on the validation slice (fit on data resolved before val_start)
    m_val = RiskModel(**kw).fit(sp["fit"], sp["fit"]["y"])
    b_val = CategoryPrior().fit(sp["fit"], sp["fit"]["y"])
    thr_model = best_f1_threshold(sp["val"]["y"], m_val.predict_proba(sp["val"]))
    thr_base = best_f1_threshold(sp["val"]["y"], b_val.predict_proba(sp["val"]))
    # evaluation models: fit on the whole train pool, applied once to the test window
    model = RiskModel(**kw).fit(sp["pool"], sp["pool"]["y"])
    base = CategoryPrior().fit(sp["pool"], sp["pool"]["y"])
    test = sp["test"].copy()
    test["p_model"], test["p_baseline"] = model.predict_proba(test), base.predict_proba(test)
    y = test["y"]
    report = {
        "thresholds": {"model": thr_model, "baseline": thr_base, "selected_on": "validation F1"},
        "model": {"at_selected_threshold": classification_metrics(y, test["p_model"], thr_model),
                  "at_0_5": classification_metrics(y, test["p_model"], 0.5)},
        "baseline": {"at_selected_threshold": classification_metrics(y, test["p_baseline"], thr_base),
                     "at_0_5": classification_metrics(y, test["p_baseline"], 0.5)},
        "class_distribution": {k: {"n": int(len(v)), "positives": int(v["y"].sum()), "rate": float(v["y"].mean())}
                               for k, v in (("fit", sp["fit"]), ("validation", sp["val"]), ("train_pool", sp["pool"]),
                                            ("test", sp["test"]))},
        "label_separation_test": {"unsold": int(y.sum()), "waste": int(test["waste_label"].astype(bool).sum()),
                                  "unsold_but_not_waste": int(((y == 1) & ~test["waste_label"].astype(bool)).sum()),
                                  "with_donations": int((test["qty_donated"] > 0).sum())},
        "split": {"test_start": sp["test_start"], "val_start": sp["val_start"],
                  "train_pool_outcome_max": sp["pool"]["outcome_date"].max(),
                  "test_prediction_min": test["prediction_at"].min(), "test_prediction_max": test["prediction_at"].max(),
                  "excluded_unresolved_before_test": int(len(sp["excluded_unresolved"]))},
        "dropped_features": model.dropped_features,
        "feature_importance_note": "not computed (HistGradientBoosting has no native importances)",
    }
    return report, test, model, thr_model


def labels_known_before(outcome_date, at):
    """Mask of labels resolved strictly before the CALENDAR DAY of timestamp `at`.

    outcome_date is date-only (stored as 00:00): a batch resolved on day d (sold out
    during trading, or expired on d) is not known at d 08:55. Comparing a date with the
    timestamp itself would wrongly admit same-day outcomes, so the cutoff is normalised
    to midnight: only outcome_date <= day(at) - 1 is known at `at`."""
    return pd.to_datetime(outcome_date) < pd.Timestamp(at).normalize()


def score_open(feat, labels, lab, end_date, seed=None, threshold=None):
    """Score perishable batches still on hand at the end (OPEN, unlabelled). The scoring model
    is trained only on labels known before the earliest of their prediction timestamps
    (resolved before that prediction's calendar day)."""
    open_ids = set(labels.loc[(labels["outcome"] == "OPEN") & labels["is_perishable"].astype(bool), "batch_id"])
    cur = feat[feat["batch_id"].isin(open_ids)].copy()
    if cur.empty:
        return cur, None
    cutoff = cur["prediction_at"].min()
    train = feat.merge(lab, on="batch_id")
    train = train[labels_known_before(train["outcome_date"], cutoff)]
    assert train["outcome_date"].max() < cutoff.normalize()
    model = RiskModel(**({} if seed is None else {"seed": seed})).fit(train, train["y"])
    cur["p_model"] = model.predict_proba(cur)
    cur["predicted_unsold"] = cur["p_model"] >= threshold if threshold is not None else np.nan
    return cur, {"train_rows": int(len(train)), "label_cutoff": cutoff.normalize(), "earliest_prediction_at": cutoff,
                 "train_outcome_max": train["outcome_date"].max()}
