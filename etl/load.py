"""Loading into the MongoDB target: versioned collection sets + one pointer.

MongoDB here is a standalone server (no replica set, no multi-collection
transactions). Consistency comes from never changing a dataset in place:

1. Ownership: the target holds etl_state {_id: "state", owner: "restocker-etl"}.
   An existing database without that marker is refused.
2. Lock: etl_lock {_id: "lock"} (unique _id, TTL on expires_at) for the run.
3. Versioned load: every collection of a run is written to its own physical
   collection ds_<run_id>__<logical>. Nothing references it until promotion,
   and after promotion it is never written again (immutable).
4. Promotion = ONE atomic single-document update of etl_state (compare-and-set
   on the expected current run id) that replaces the whole logical -> physical
   map, moves the old map to `previous`, and sets status COMPLETE. Before that
   write readers see only the old dataset; after it, only the new one. There is
   no intermediate state.
5. Retention: the current and the previous dataset are kept (rollback = one
   pointer swap). Older ds_* sets and ds_* sets of dead runs are dropped after
   a successful promotion, while this run holds the lock.
6. Failure before the pointer write: this run's ds_* collections are dropped
   (never one that etl_state references) and etl_state is not touched.

Legacy layout (ETL 1.0.0): unversioned collections named after the logical
names and no `current` entry in etl_state. It is read by etl/reader.py and, on
the next promotion, kept as the `previous` dataset (rollback target).
"""

import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError

from collections_spec import COLLECTIONS, DATASET_PREFIX, physical_name
from settings import ETL_NAME, SafetyError, check_target

LOCK_TTL = timedelta(hours=6)
LAYOUT = "versioned-v2"


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def canonical(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(type(value))


def collection_hash(collection):
    """SHA-256 over documents sorted by _id, as canonical JSON."""
    digest = hashlib.sha256()
    count = 0
    for doc in collection.find({}, sort=[("_id", ASCENDING)]):
        digest.update(json.dumps(doc, sort_keys=True, default=canonical, separators=(",", ":")).encode())
        digest.update(b"\n")
        count += 1
    return digest.hexdigest(), count


def legacy_entry(db, state):
    """Describe a COMPLETE legacy (1.0.0, unversioned) dataset as a dataset entry, else None."""
    if state.get("current") or state.get("status") != "COMPLETE" or not state.get("current_run_id"):
        return None
    existing = set(db.list_collection_names())
    return {"run_id": state["current_run_id"], "layout": "legacy-unversioned",
            "dataset_hash": state.get("dataset_hash"), "etl_version": state.get("etl_version"),
            "promoted_at": state.get("promoted_at"),
            "collections": {c: {"physical": c} for c in COLLECTIONS if c in existing}}


def referenced_physical(state):
    names = set()
    for key in ("current", "previous"):
        entry = (state or {}).get(key) or {}
        names |= {m["physical"] for m in entry.get("collections", {}).values()}
    return names


class TargetStore:
    def __init__(self, client, name, run_id):
        self.name = check_target(name)
        self.db = client[name]
        self.run_id = run_id
        self.locked = False
        self.base_run_id = None

    # ---------------------------------------------------------------- ownership / lock
    def ensure_owned(self):
        existing = set(self.db.list_collection_names())
        state = self.db.etl_state.find_one({"_id": "state"}) if "etl_state" in existing else None
        if existing and (state is None or state.get("owner") != ETL_NAME):
            raise SafetyError(f"MongoDB database {self.name} exists but is not owned by {ETL_NAME}")
        if state is None:
            try:
                self.db.etl_state.insert_one({"_id": "state", "owner": ETL_NAME, "status": "EMPTY", "layout": LAYOUT,
                                              "created_at": utcnow(), "current_run_id": None,
                                              "current": None, "previous": None})
            except DuplicateKeyError:
                pass                            # created concurrently by another owner-run
        return self.db.etl_state.find_one({"_id": "state"})

    def acquire_lock(self):
        self.db.etl_lock.create_index("expires_at", expireAfterSeconds=0, name="ttl_expires_at")
        now = utcnow()
        try:
            self.db.etl_lock.insert_one({"_id": "lock", "run_id": self.run_id, "acquired_at": now,
                                         "expires_at": now + LOCK_TTL})
        except DuplicateKeyError:
            holder = self.db.etl_lock.find_one({"_id": "lock"}) or {}
            raise SafetyError(f"another ETL run holds the lock on {self.name} (run {holder.get('run_id')})") from None
        self.locked = True
        # the dataset this run will replace; promotion is refused if etl_state moved meanwhile
        self.base_run_id = (self.db.etl_state.find_one({"_id": "state"}) or {}).get("current_run_id")

    def release_lock(self):
        if self.locked:
            self.db.etl_lock.delete_one({"_id": "lock", "run_id": self.run_id})
            self.locked = False

    # ---------------------------------------------------------------- versioned load
    def physical(self, collection):
        if collection not in COLLECTIONS:
            raise SafetyError(f"unknown target collection {collection!r}")
        return physical_name(self.run_id, collection)

    def insert(self, collection, docs):
        if docs:
            self.db[self.physical(collection)].insert_many(docs, ordered=True)

    def staging(self, collection):
        """This run's (not yet promoted) physical collection."""
        return self.db[self.physical(collection)]

    def ensure_all_staged(self):
        existing = set(self.db.list_collection_names())
        for collection, spec in COLLECTIONS.items():   # empty collections are still part of the set
            name = self.physical(collection)
            if name not in existing:
                self.db.create_collection(name)
            for fields in spec["indexes"]:
                self.db[name].create_index([(f, ASCENDING) for f in fields])

    def drop_own(self):
        """Failure cleanup: drop this run's collections unless etl_state references them."""
        keep = referenced_physical(self.db.etl_state.find_one({"_id": "state"}))
        prefix = physical_name(self.run_id, "")
        for name in self.db.list_collection_names():
            if name.startswith(prefix) and name not in keep:
                self.db.drop_collection(name)

    # ---------------------------------------------------------------- promotion (one write)
    def promote(self, manifest, meta):
        """Atomically switch the active dataset to this run (single-document CAS)."""
        if set(manifest) != set(COLLECTIONS):
            raise SafetyError("manifest does not cover every logical collection")
        existing = set(self.db.list_collection_names())
        for collection, info in manifest.items():       # the set must be complete before it is exposed
            if info["physical"] not in existing or self.db[info["physical"]].count_documents({}) != info["count"]:
                raise SafetyError(f"physical collection for {collection} missing or changed before promotion")
        state = self.db.etl_state.find_one({"_id": "state"})
        expected = self.base_run_id                       # captured when the lock was acquired
        if state.get("current_run_id") != expected:
            raise SafetyError("etl_state changed during the run; promotion refused")
        previous = state.get("current") or legacy_entry(self.db, state)
        current = {"run_id": self.run_id, "layout": LAYOUT, "promoted_at": utcnow(), "collections": manifest, **meta}
        result = self.db.etl_state.update_one(
            {"_id": "state", "owner": ETL_NAME, "current_run_id": expected},
            {"$set": {"status": "COMPLETE", "layout": LAYOUT, "current_run_id": self.run_id, "current": current,
                      "previous": previous, "dataset_hash": meta["dataset_hash"],
                      "etl_version": meta["etl_version"], "promoted_at": current["promoted_at"]}})
        if result.matched_count != 1:
            raise SafetyError("etl_state changed during the run; promotion refused")
        return current

    def rollback(self):
        """Swap current and previous in one atomic write (previous must still exist)."""
        state = self.db.etl_state.find_one({"_id": "state"})
        cur, prev = state.get("current"), state.get("previous")
        if not cur or not prev:
            raise SafetyError("no previous dataset to roll back to")
        existing = set(self.db.list_collection_names())
        missing = [m["physical"] for m in prev["collections"].values() if m["physical"] not in existing]
        if missing:
            raise SafetyError(f"previous dataset is incomplete: {missing[:3]}")
        result = self.db.etl_state.update_one(
            {"_id": "state", "current_run_id": cur["run_id"]},
            {"$set": {"status": "COMPLETE", "current_run_id": prev["run_id"], "current": prev, "previous": cur,
                      "dataset_hash": prev.get("dataset_hash"), "etl_version": prev.get("etl_version"),
                      "rolled_back_at": utcnow()}})
        if result.matched_count != 1:
            raise SafetyError("etl_state changed concurrently; rollback refused")
        return prev["run_id"]

    def drop_unreferenced(self):
        """Retention after a successful promotion (lock held): drop every ds_* collection that
        neither the current nor the previous dataset references. Legacy unversioned
        collections are never dropped automatically."""
        keep = referenced_physical(self.db.etl_state.find_one({"_id": "state"}))
        dropped = []
        for name in self.db.list_collection_names():
            if name.startswith(DATASET_PREFIX) and name not in keep:
                self.db.drop_collection(name)
                dropped.append(name)
        return dropped
