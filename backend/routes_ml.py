"""Read-only API over the synthetic ML outputs (Phase 4D forecasts, Phase 4E batch risk).

ADVISORY, SYNTHETIC DATA: these predictions were produced from the synthetic
dataset (restocker_synthetic_v2 via an ETL 1.1.0 target). Their product and
batch IDs refer to that dataset, NOT to the operational inventory. Nothing here
trains a model, writes to MongoDB, or touches MySQL (inventory_batch.risk_score
is the operational heuristic and is never updated from these predictions).

Selection rules
  forecasts: latest COMPLETE run in forecast_runs (or ?run_id=); model hgb_poisson
             by default; seasonal_naive only when ?model=seasonal_naive|all.
  risk:      latest COMPLETE run in risk_runs whose open_scoring_version is
             CURRENT_OPEN_RISK_VERSION. ?set=current -> prediction_set
             current_open_batches AND model_version CURRENT_OPEN_RISK_VERSION
             (superseded 1.0.0 open-batch records are never returned as current);
             ?set=evaluation -> historical out_of_time_evaluation records of that
             run's dataset and evaluation model version.
"""

import sys
from datetime import datetime, time
from pathlib import Path

from flask import Blueprint, jsonify, request

import extensions
from auth import MANAGER, STAFF, roles
from config import Config
from db_utils import ApiError, query_choice, query_date, query_int

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etl"))
from reader import open_dataset  # noqa: E402  (ETL 1.1.0 consumer helper)

ml_api = Blueprint("ml_api", __name__, url_prefix="/api")

PRIMARY_FORECAST_MODEL = "hgb_poisson"
FORECAST_MODELS = ("HGB_POISSON", "SEASONAL_NAIVE", "ALL")
CURRENT_OPEN_RISK_VERSION = "hgb-unsold-risk-1.0.1"     # ml/risk/risk_models.OPEN_SCORING_VERSION
RISK_SETS = ("CURRENT", "EVALUATION")
DISCLAIMER = ("Synthetic-data predictions (advisory only). IDs refer to the synthetic dataset, not to "
              "operational inventory; not validated on real retail data.")


def ml_db(name):
    return extensions.mongo_client[name]


def iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def query_flag(name):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    if raw.lower() not in ("true", "false"):
        raise ApiError(400, f"{name} must be true or false")
    return raw.lower() == "true"


def dataset_meta(dataset):
    return {k: dataset.get(k) for k in ("etl_db", "dataset_run_id", "dataset_hash", "etl_version")}


def product_names(etl_db):
    """Product names from the synthetic dataset the predictions were made on (read-only)."""
    try:
        ds = open_dataset(extensions.mongo_client, etl_db)
        return {d["product_id"]: d.get("name") for d in ds["products"].find({}, {"product_id": 1, "name": 1})}
    except Exception:  # noqa: BLE001 - names are optional decoration; never fail the request
        return {}


# ---------------------------------------------------------------- forecasts
@ml_api.get("/forecasts/demand")
@roles(MANAGER, STAFF)
def demand_forecasts():
    product_id = query_int("product_id", minimum=1)
    # date_from/date_to as in /api/sales and /api/reports/sales; from/to kept as aliases
    date_from = query_date("date_from") or query_date("from")
    date_to = query_date("date_to") or query_date("to")
    if date_from and date_to and date_from > date_to:
        raise ApiError(400, "from must be on or before to")
    model = (query_choice("model", FORECAST_MODELS) or "HGB_POISSON").lower()
    run_id = request.args.get("run_id") or None
    db = ml_db(Config.FORECAST_DB_NAME)
    flt = {"status": "COMPLETE"}
    if run_id:
        flt["_id"] = run_id
    run = db.forecast_runs.find_one(flt, sort=[("completed_at", -1), ("_id", -1)])
    if run is None:
        raise ApiError(404, "No completed demand forecast run is available" + (f" for run_id {run_id}" if run_id else ""))
    q = {"forecast_run_id": run["_id"]}
    if model != "all":
        q["model_id"] = model
    if product_id is not None:
        q["product_id"] = product_id
    if date_from or date_to:
        q["forecast_date"] = {}
        if date_from:
            q["forecast_date"]["$gte"] = datetime.combine(date_from, time())
        if date_to:
            q["forecast_date"]["$lte"] = datetime.combine(date_to, time())
    docs = list(db.demand_forecasts.find(q, sort=[("product_id", 1), ("forecast_date", 1), ("model_id", 1)]))
    names = product_names(run["dataset"]["etl_db"]) if docs else {}
    rows = [{"product_id": d["product_id"], "product_name": names.get(d["product_id"]),
             "forecast_date": d["forecast_date"].date().isoformat(), "horizon_days": d["horizon_days"],
             "predicted_demand": d["predicted_demand"], "target": d["target"], "model_id": d["model_id"],
             "model_version": d["model_version"], "run_id": d["forecast_run_id"], "is_synthetic": d["synthetic"] is True}
            for d in docs]
    body = {"data": rows, "count": len(rows), "is_synthetic": True, "disclaimer": DISCLAIMER,
            "forecast_run": {"run_id": run["_id"], "origin_date": iso(run.get("origin_date")),
                             "generated_at": iso(run.get("generated_at")), "primary_model": PRIMARY_FORECAST_MODEL,
                             "model_version": run.get("model_version"), "baseline_version": run.get("baseline_version"),
                             "dataset": dataset_meta(run["dataset"]),
                             "generator": run["dataset"].get("generator"), "note": run["dataset"].get("note")},
            "filters": {"model": model, "product_id": product_id, "from": iso(date_from), "to": iso(date_to)}}
    if not rows:
        body["message"] = "No forecasts match the filters"
    return jsonify(body)


# ---------------------------------------------------------------- batch risk
def current_risk_run(db):
    return db.risk_runs.find_one({"status": "COMPLETE", "open_scoring_version": CURRENT_OPEN_RISK_VERSION},
                                 sort=[("completed_at", -1), ("_id", -1)])


@ml_api.get("/risk/batches")
@roles(MANAGER, STAFF)
def batch_risk():
    which = (query_choice("set", RISK_SETS) or "CURRENT").lower()
    batch_id = query_int("batch_id", minimum=1)
    product_id = query_int("product_id", minimum=1)
    flagged = query_flag("predicted_unsold")
    db = ml_db(Config.RISK_DB_NAME)
    run = current_risk_run(db)
    if run is None:
        raise ApiError(404, f"No completed risk run with open-batch scoring {CURRENT_OPEN_RISK_VERSION} is available")
    dataset_hash = run["dataset"]["dataset_hash"]
    if which == "current":
        q = {"prediction_set": "current_open_batches", "model_version": CURRENT_OPEN_RISK_VERSION}
    else:
        q = {"prediction_set": "out_of_time_evaluation", "model_version": run["model_version"]}
    q["dataset.dataset_hash"] = dataset_hash
    if batch_id is not None:
        q["batch_id"] = batch_id
    if product_id is not None:
        q["product_id"] = product_id
    if flagged is not None:
        q["predicted_unsold"] = flagged
    docs = list(db.batch_risk_predictions.find(q, sort=[("risk_probability", -1), ("batch_id", 1)]))
    rows = [{"batch_id": d["batch_id"], "product_id": d["product_id"], "prediction_at": iso(d["prediction_at"]),
             "risk_probability": d["risk_probability"], "decision_threshold": d["decision_threshold"],
             "predicted_unsold": d["predicted_unsold"], "prediction_set": d["prediction_set"],
             "model_id": d["model_id"], "model_version": d["model_version"], "run_id": d["risk_run_id"],
             "is_synthetic": d["synthetic"] is True,
             "provenance": {"trained_on": d["provenance"].get("trained_on"),
                            "label_cutoff": iso(d["provenance"].get("label_cutoff")),
                            "train_rows": d["provenance"].get("train_rows"),
                            "feature_set_version": d["provenance"].get("feature_set_version")}}
            for d in docs]
    body = {"data": rows, "count": len(rows), "is_synthetic": True, "disclaimer": DISCLAIMER,
            "advisory_only": "Not the operational inventory_batch.risk_score; donation eligibility is "
                             "decided by sp_match_donations only.",
            "selection": {"set": which, "risk_run_id": run["_id"],
                          "model_version": q["model_version"], "current_open_version_rule": CURRENT_OPEN_RISK_VERSION,
                          "superseded_runs": run.get("supersedes_open_predictions_of_runs", [])},
            "dataset": dataset_meta(run["dataset"]), "target": run.get("target")}
    if not rows:
        body["message"] = "No risk predictions match the filters"
    return jsonify(body)
