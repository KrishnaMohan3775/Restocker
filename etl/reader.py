"""Shared helper for consumers of the ETL output (analytics, Phase 4D models).

Always open the dataset through this module, never by collection name:

    from reader import open_dataset
    ds = open_dataset(mongo_client, "restocker_synthetic_analytics")
    for doc in ds["sales_lines"].find({"sold_at": {"$lt": t}}): ...
    ds.safety("batch_outcomes")     # -> "outcome_label"

open_dataset() reads etl_state ONCE and pins the logical -> physical map of
the dataset that is COMPLETE at that moment. Promoted physical collections are
immutable and the previous dataset is retained, so every read through the same
Dataset object sees one consistent dataset even if a newer run is promoted
meanwhile (ds.is_current() tells whether a newer one exists).
"""

from collections_spec import COLLECTIONS
from settings import ETL_NAME, check_target


class DatasetUnavailable(Exception):
    pass


class Dataset:
    def __init__(self, db, entry, which):
        self.db = db
        self.which = which
        self.run_id = entry["run_id"]
        self.layout = entry.get("layout")
        self.dataset_hash = entry.get("dataset_hash")
        self.entry = entry
        self.mapping = {c: m["physical"] for c, m in entry["collections"].items()}

    def __getitem__(self, logical):
        if logical not in self.mapping:
            raise KeyError(f"{logical!r} is not part of dataset {self.run_id}")
        return self.db[self.mapping[logical]]

    def __getattr__(self, logical):
        if logical.startswith("_") or logical not in self.__dict__.get("mapping", {}):
            raise AttributeError(logical)
        return self[logical]

    def names(self):
        return sorted(self.mapping)

    def safety(self, logical):
        info = self.entry["collections"].get(logical, {})
        return info.get("safety") or COLLECTIONS[logical]["safety"]

    def is_current(self):
        state = self.db.etl_state.find_one({"_id": "state"}, {"current_run_id": 1, "status": 1}) or {}
        return state.get("status") == "COMPLETE" and state.get("current_run_id") == self.run_id


def resolve(db, which="current"):
    """Return the dataset entry (`current` or `previous`) recorded in etl_state."""
    state = db.etl_state.find_one({"_id": "state"})
    if not state or state.get("owner") != ETL_NAME:
        raise DatasetUnavailable(f"{db.name} is not an ETL target")
    if "current" in state or state.get("layout"):
        entry = state.get(which)
        if not entry or (which == "current" and state.get("status") != "COMPLETE"):
            raise DatasetUnavailable(f"{db.name} has no {which} dataset")
        return entry
    # legacy layout (ETL 1.0.0): logical names are physical names, trusted only when COMPLETE
    if which != "current" or state.get("status") != "COMPLETE":
        raise DatasetUnavailable(f"{db.name} (legacy layout) has no trustworthy {which} dataset")
    existing = set(db.list_collection_names())
    return {"run_id": state["current_run_id"], "layout": "legacy-unversioned", "dataset_hash": state.get("dataset_hash"),
            "collections": {c: {"physical": c} for c in COLLECTIONS if c in existing}}


def open_dataset(client, name, which="current"):
    db = client[check_target(name)]
    return Dataset(db, resolve(db, which), which)
