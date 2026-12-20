"""RESTOCKER batch-level unsold-risk prediction (Phase 4E.1) - SYNTHETIC DATA ONLY.

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I ml/risk/run_risk.py --etl-target <ETL 1.1.0 db>
        [--risk-db restocker_synthetic_risk] [--test-days 90] [--val-days 90] [--seed 20241101]

Steps: load via etl/reader.py (gate) -> point-in-time features at received_date 08:55 ->
chronological train/validation/test -> baseline + classifier -> metrics ->
persist out-of-time test predictions and current (OPEN) batch predictions.
"""

import argparse
import hashlib
import json
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "etl"))

import pandas as pd  # noqa: E402
from pymongo import MongoClient  # noqa: E402

import risk_data  # noqa: E402
import risk_features as rf  # noqa: E402
import risk_pipeline as rp  # noqa: E402
from risk_models import (BASELINE_ID, BASELINE_VERSION, DEFAULT_SEED, LABEL_CUTOFF_RULE, MODEL_ID,  # noqa: E402
                         MODEL_PARAMS, MODEL_VERSION, OPEN_SCORING_VERSION)
from risk_store import RiskStore  # noqa: E402
from settings import mongo_uri  # noqa: E402

RISK_DB_DEFAULT = "restocker_synthetic_risk"
TARGET = "unsold_risk_label (qty_not_sold > 0; donated units count as not sold; not the waste label)"
DISCLAIMER = ("SYNTHETIC DATA RESULT: labels come from the simulated store policy (heuristic markdowns and "
              "donations); not validated on real retail data.")
FEATURE_SET_VERSION = "risk-features-1.0.0"


def jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, pd.Timestamp):
        return obj.to_pydatetime()
    if hasattr(obj, "item"):
        return obj.item()
    return obj


def run_id_for(prov, config):
    key = json.dumps({"dataset_run_id": prov["dataset_run_id"], "dataset_hash": prov["dataset_hash"],
                      "model": MODEL_VERSION, "open_scoring": OPEN_SCORING_VERSION,
                      "label_cutoff_rule": LABEL_CUTOFF_RULE, "baseline": BASELINE_VERSION, "features": rf.FEATURES,
                      "feature_set": FEATURE_SET_VERSION, "config": config}, sort_keys=True, default=str)
    return "risk_" + hashlib.sha256(key.encode()).hexdigest()[:20]


def record(row, run_id, prov, gen_at, prediction_set, threshold, provenance, version=MODEL_VERSION):
    at = row.prediction_at.to_pydatetime()
    return {"_id": f"{prov['dataset_hash'][:16]}:{int(row.batch_id)}:{at.isoformat()}:{MODEL_ID}:{version}",
            "risk_run_id": run_id, "batch_id": int(row.batch_id), "product_id": int(row.product_id),
            "prediction_at": at, "risk_probability": round(float(row.p_model), 6),
            "decision_threshold": None if threshold is None else round(float(threshold), 6),
            "predicted_unsold": None if threshold is None else bool(row.p_model >= threshold),
            "prediction_set": prediction_set, "target": TARGET, "model_id": MODEL_ID, "model_version": version,
            "generated_at": gen_at, "synthetic": True,
            "dataset": {k: prov[k] for k in ("etl_db", "dataset_run_id", "dataset_hash", "etl_version")},
            "provenance": provenance}


def run(etl_target, risk_db=RISK_DB_DEFAULT, test_days=90, val_days=90, seed=DEFAULT_SEED, client=None, log=print):
    own = client is None
    client = client or MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000)
    try:
        store = RiskStore(client, risk_db)
        inputs, labels, prov, end_date = risk_data.load(client, etl_target)
        config = {"test_days": test_days, "val_days": val_days, "seed": seed, "params": MODEL_PARAMS,
                  "prediction_time": "received_date 08:55"}
        run_id = run_id_for(prov, config)
        superseded = sorted(store.db.batch_risk_predictions.distinct("risk_run_id", {
            "prediction_set": "current_open_batches", "dataset.dataset_hash": prov["dataset_hash"],
            "model_version": {"$ne": OPEN_SCORING_VERSION}}))                       # read-only lookup
        run_doc = store.begin(run_id, {"model_id": MODEL_ID, "model_version": MODEL_VERSION,
                                       "open_scoring_version": OPEN_SCORING_VERSION,
                                       "label_cutoff_rule": LABEL_CUTOFF_RULE,
                                       "supersedes_open_predictions_of_runs": superseded,
                                       "baseline_id": BASELINE_ID,
                                       "baseline_version": BASELINE_VERSION, "target": TARGET, "config": config,
                                       "features": rf.FEATURES, "feature_set_version": FEATURE_SET_VERSION,
                                       "dataset": prov, "disclaimer": DISCLAIMER})
        try:
            log(f"risk run {run_id}: dataset {etl_target} run {prov['dataset_run_id']} (synthetic)")
            feat = rf.build(inputs)
            lab = rp.eligible_labels(labels, end_date)
            report, test, model, thr = rp.evaluate(feat, lab, end_date, seed, test_days, val_days)
            current, cur_info = rp.score_open(feat, labels, lab, end_date, seed, thr)
            gen_at = run_doc["generated_at"]
            base_prov = {"note": prov["note"], "source_mysql_db": prov["source_mysql_db"], "generator": prov["generator"],
                         "feature_set_version": FEATURE_SET_VERSION,
                         "features_sha256": hashlib.sha256(json.dumps(rf.FEATURES).encode()).hexdigest()[:16],
                         "prediction_time_rule": "received_date 08:55 (receipt-day snapshot)", "seed": seed}
            eval_prov = {**base_prov, "trained_on": "labels known before test_start",
                         "label_cutoff": report["split"]["test_start"].to_pydatetime(),
                         "train_rows": report["class_distribution"]["train_pool"]["n"]}
            records = [record(r, run_id, prov, gen_at, "out_of_time_evaluation", thr, eval_prov)
                       for r in test.itertuples(index=False)]
            if cur_info:
                cur_prov = {**base_prov, "trained_on": "labels resolved before the calendar day of the earliest "
                                                       "open-batch prediction", "label_cutoff_rule": LABEL_CUTOFF_RULE,
                            "label_cutoff": cur_info["label_cutoff"].to_pydatetime(),
                            "train_outcome_max": cur_info["train_outcome_max"].to_pydatetime(),
                            "train_rows": cur_info["train_rows"]}
                records += [record(r, run_id, prov, gen_at, "current_open_batches", thr, cur_prov, OPEN_SCORING_VERSION)
                            for r in current.itertuples(index=False)]
            rows = [{"batch_id": int(r.batch_id), "prediction_at": r.prediction_at.to_pydatetime(),
                     "p_model": round(float(r.p_model), 6), "p_baseline": round(float(r.p_baseline), 6), "y": int(r.y)}
                    for r in test.itertuples(index=False)]
            evaluation = jsonable({"_id": run_id, "risk_run_id": run_id, "synthetic": True, "disclaimer": DISCLAIMER,
                                   "target": TARGET, **report, "test_predictions": rows})
            w_rec = store.write("batch_risk_predictions", records, compare=("risk_probability", "prediction_at",
                                                                             "model_version", "batch_id"))
            w_ev = store.write("risk_evaluations", [evaluation], compare=("model", "baseline", "test_predictions"))
            summary = {"records": len(records), "out_of_time_records": len(test),
                       "current_open_records": 0 if current is None else len(current),
                       "eligible_labelled_batches": int(len(lab)), "feature_rows": int(len(feat)),
                       "model_test": evaluation["model"]["at_selected_threshold"],
                       "baseline_test": evaluation["baseline"]["at_selected_threshold"]}
            store.complete(run_id, summary)
        except Exception as error:
            store.fail(run_id, f"{type(error).__name__}: {error}")
            raise
        return {"run_id": run_id, "evaluation": evaluation, "summary": summary,
                "writes": {"predictions": w_rec, "evaluation": w_ev}, "features": feat, "test": test,
                "current": current, "provenance": prov}
    finally:
        if own:
            client.close()


def main():
    p = argparse.ArgumentParser(description="RESTOCKER batch unsold-risk prediction (synthetic data)")
    p.add_argument("--etl-target", required=True)
    p.add_argument("--risk-db", default=RISK_DB_DEFAULT)
    p.add_argument("--test-days", type=int, default=90)
    p.add_argument("--val-days", type=int, default=90)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    a = p.parse_args()
    try:
        res = run(a.etl_target, a.risk_db, a.test_days, a.val_days, a.seed)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    ev, s = res["evaluation"], res["summary"]
    print(DISCLAIMER)
    print("class distribution:", {k: (v["n"], v["positives"], round(v["rate"], 3)) for k, v in ev["class_distribution"].items()})
    print("split:", {k: str(v) for k, v in ev["split"].items()})
    print("thresholds (validation F1):", ev["thresholds"])
    for m in ("model", "baseline"):
        for t in ("at_selected_threshold", "at_0_5"):
            x = ev[m][t]
            print(f"  {m:<8} {t:<22} thr={x['threshold']:.4f} P={x['precision']} R={x['recall']} F1={x['f1']} "
                  f"ROC-AUC={x['roc_auc']} PR-AUC={x['pr_auc']} brier={x['brier']:.4f} CM={x['confusion']}")
    print(f"records: {s['records']} (out-of-time {s['out_of_time_records']}, open {s['current_open_records']}) writes={res['writes']}")
    print(f"risk_run_id: {res['run_id']}\nSTATUS: COMPLETE")


if __name__ == "__main__":
    main()
