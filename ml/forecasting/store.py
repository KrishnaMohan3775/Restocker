"""Persistence of forecasts in MongoDB (separate from ETL datasets; never touches source data).

Database: restocker_synthetic_forecasts (default) or restocker_test_fc_* (tests).
  fc_state              owner marker {_id: "state", owner: "restocker-forecast"}
  forecast_runs         one document per forecast run (status RUNNING -> COMPLETE)
  demand_forecasts      one document per (forecast run, product, forecast date, model)
  forecast_evaluations  backtest metrics of the run

forecast_run_id is deterministic: a hash of the dataset run/hash, model and
baseline versions, configuration and forecast origin. _id of a forecast record
is "<forecast_run_id>:<product_id>:<YYYY-MM-DD>:<model_id>" and a unique index
covers (forecast_run_id, product_id, forecast_date, model_id). Writes are
insert-if-absent, so re-running the same forecast creates no duplicates and
keeps the original generation timestamp; re-run values are compared with the
stored ones and any difference is an error (non-reproducible run).
"""

import re
from datetime import datetime, timezone

from pymongo import ASCENDING, UpdateOne

FC_RE = re.compile(r"(restocker_synthetic_forecasts[a-z0-9_]*|restocker_test_fc_[a-z0-9_]+)")
OWNER = "restocker-forecast"
PROTECTED = {"restocker_analytics", "restocker_auth", "admin", "config", "local"}


class ForecastStoreError(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def check_forecast_db(name):
    if not isinstance(name, str) or name in PROTECTED or not FC_RE.fullmatch(name):
        raise ForecastStoreError(f"refusing forecast database {name!r}")
    return name


class ForecastStore:
    def __init__(self, client, name):
        self.db = client[check_forecast_db(name)]
        existing = set(self.db.list_collection_names())
        if "etl_state" in existing:
            raise ForecastStoreError(f"{name} is an ETL dataset database")
        state = self.db.fc_state.find_one({"_id": "state"}) if existing else None
        if existing and (state is None or state.get("owner") != OWNER):
            raise ForecastStoreError(f"{name} exists but is not owned by {OWNER}")
        if state is None:
            self.db.fc_state.update_one({"_id": "state"}, {"$setOnInsert": {"owner": OWNER, "created_at": utcnow()}},
                                        upsert=True)
        self.db.demand_forecasts.create_index(
            [("forecast_run_id", ASCENDING), ("product_id", ASCENDING), ("forecast_date", ASCENDING),
             ("model_id", ASCENDING)], unique=True, name="uniq_run_product_date_model")
        self.db.demand_forecasts.create_index([("product_id", ASCENDING), ("forecast_date", ASCENDING)])

    def begin(self, run_id, run_doc):
        """Create the run (status RUNNING) or reuse it; returns its generation timestamp."""
        self.db.forecast_runs.update_one({"_id": run_id}, {"$setOnInsert": {**run_doc, "status": "RUNNING",
                                                                          "generated_at": utcnow()}}, upsert=True)
        return self.db.forecast_runs.find_one({"_id": run_id})

    def write(self, collection, docs, compare):
        """Insert-if-absent; then every stored doc must equal the new one on `compare` fields."""
        if not docs:
            return {"inserted": 0, "existing": 0}
        res = self.db[collection].bulk_write([UpdateOne({"_id": d["_id"]}, {"$setOnInsert": d}, upsert=True)
                                              for d in docs], ordered=True)
        stored = {d["_id"]: d for d in self.db[collection].find({"_id": {"$in": [d["_id"] for d in docs]}})}
        for d in docs:
            for f in compare:
                if stored[d["_id"]].get(f) != d.get(f):
                    raise ForecastStoreError(f"non-reproducible re-run: {d['_id']} field {f} differs")
        return {"inserted": res.upserted_count, "existing": len(docs) - res.upserted_count}

    def complete(self, run_id, summary):
        self.db.forecast_runs.update_one({"_id": run_id}, {"$set": {"status": "COMPLETE", "completed_at": utcnow(),
                                                                    **summary}})

    def fail(self, run_id, error):
        self.db.forecast_runs.update_one({"_id": run_id, "status": {"$ne": "COMPLETE"}},
                                         {"$set": {"status": "FAILED", "error": error[:2000]}})
