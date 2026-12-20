"""Persistence of batch-risk predictions (separate MongoDB database; never touches
inventory_batch.risk_score, ETL datasets or forecast data).

Database: restocker_synthetic_risk (default) or restocker_test_* scratch databases.
  risk_state              owner marker {_id: "state", owner: "restocker-risk"}
  risk_runs               one document per run (RUNNING -> COMPLETE / FAILED)
  batch_risk_predictions  one document per (dataset hash, batch, prediction timestamp, model, version)
  risk_evaluations        evaluation metrics + per-batch test predictions and labels (audit)

The record _id and a unique index cover (dataset_hash, batch_id, prediction_at,
model_id, model_version). Writes are insert-if-absent; a re-run must reproduce the
stored values exactly (else ForecastStore-style error), so there are no duplicates.
"""

import re
from datetime import datetime, timezone

from pymongo import ASCENDING, UpdateOne

RISK_RE = re.compile(r"(restocker_synthetic_risk[a-z0-9_]*|restocker_test_[a-z0-9_]+)")
OWNER = "restocker-risk"
PROTECTED = {"restocker", "restocker_analytics", "restocker_auth", "restocker_synthetic_analytics",
             "restocker_synthetic_forecasts", "admin", "config", "local"}
FOREIGN_MARKERS = ("etl_state", "fc_state")


class RiskStoreError(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def check_risk_db(name):
    if not isinstance(name, str) or name in PROTECTED or not RISK_RE.fullmatch(name):
        raise RiskStoreError(f"refusing risk database {name!r}")
    return name


class RiskStore:
    def __init__(self, client, name):
        self.db = client[check_risk_db(name)]
        existing = set(self.db.list_collection_names())
        if existing & set(FOREIGN_MARKERS):
            raise RiskStoreError(f"{name} belongs to the ETL or the forecasting module")
        state = self.db.risk_state.find_one({"_id": "state"}) if existing else None
        if existing and (state is None or state.get("owner") != OWNER):
            raise RiskStoreError(f"{name} exists but is not owned by {OWNER}")
        if state is None:
            self.db.risk_state.update_one({"_id": "state"}, {"$setOnInsert": {"owner": OWNER, "created_at": utcnow()}},
                                          upsert=True)
        self.db.batch_risk_predictions.create_index(
            [("dataset.dataset_hash", ASCENDING), ("batch_id", ASCENDING), ("prediction_at", ASCENDING),
             ("model_id", ASCENDING), ("model_version", ASCENDING)], unique=True, name="uniq_dataset_batch_time_model")
        self.db.batch_risk_predictions.create_index([("risk_run_id", ASCENDING), ("prediction_set", ASCENDING)])

    def begin(self, run_id, doc):
        self.db.risk_runs.update_one({"_id": run_id}, {"$setOnInsert": {**doc, "status": "RUNNING",
                                                                      "generated_at": utcnow()}}, upsert=True)
        return self.db.risk_runs.find_one({"_id": run_id})

    def write(self, collection, docs, compare):
        if not docs:
            return {"inserted": 0, "existing": 0}
        res = self.db[collection].bulk_write([UpdateOne({"_id": d["_id"]}, {"$setOnInsert": d}, upsert=True)
                                              for d in docs], ordered=True)
        stored = {d["_id"]: d for d in self.db[collection].find({"_id": {"$in": [d["_id"] for d in docs]}})}
        for d in docs:
            for f in compare:
                if stored[d["_id"]].get(f) != d.get(f):
                    raise RiskStoreError(f"non-reproducible re-run: {d['_id']} field {f} differs")
        return {"inserted": res.upserted_count, "existing": len(docs) - res.upserted_count}

    def complete(self, run_id, summary):
        self.db.risk_runs.update_one({"_id": run_id}, {"$set": {"status": "COMPLETE", "completed_at": utcnow(), **summary}})

    def fail(self, run_id, error):
        self.db.risk_runs.update_one({"_id": run_id, "status": {"$ne": "COMPLETE"}},
                                     {"$set": {"status": "FAILED", "error": error[:2000]}})
