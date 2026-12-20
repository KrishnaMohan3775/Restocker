"""Promote the ETL 1.1.0 dataset into restocker_synthetic_analytics, keeping 1.0.0 for rollback.

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/promote_analytics.py rehearse   # full rehearsal on a NEW copy
    backend/.venv/Scripts/python.exe -I demo/promote_analytics.py apply      # the real promotion (after rehearsal)
    backend/.venv/Scripts/python.exe -I etl/run_etl.py --rollback --target restocker_synthetic_analytics   # rollback

Mechanism (existing ETL code, unchanged): etl/run_etl.run(restocker_synthetic_v2 -> target).
* 1.1.0 is loaded into NEW versioned collections ds_<run_id>__* and made current with ONE
  atomic etl_state update. The 1.0.0 collections (unversioned names) are not touched; they
  become etl_state.previous (layout legacy-unversioned) and remain readable.
* Rollback = one atomic swap of current/previous (run_etl.py --rollback); roll forward the same.
* Verification (both modes): every pre-existing collection except etl_state/etl_runs/etl_lock is
  byte-identical afterwards; the new dataset hash equals the published 1.1.0 dataset; the reader
  resolves current (1.1.0) and previous (1.0.0) correctly.
"""

import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "etl"))
sys.path.insert(0, str(REPO / "ml" / "forecasting"))

from pymongo import MongoClient  # noqa: E402

import run_etl  # noqa: E402
from reader import open_dataset  # noqa: E402
from settings import mongo_uri  # noqa: E402

TARGET = "restocker_synthetic_analytics"
REHEARSAL = "restocker_synthetic_analytics_rehearsal"
PUBLISHED = "restocker_test_etl_4d1"            # the 1.1.0 dataset the ML models were trained on
ETL_META = {"etl_state", "etl_runs", "etl_lock"}


def coll_hash(coll):
    h = hashlib.sha256()
    for d in coll.find({}, sort=[("_id", 1)]):
        h.update(json.dumps(d, sort_keys=True, default=str).encode())
    idx = sorted((i["name"], json.dumps(i["key"], default=str)) for i in coll.list_indexes())
    return h.hexdigest(), idx


def snapshot(db):
    return {c: coll_hash(db[c]) for c in db.list_collection_names()}


def copy_db(client, src, dst):
    if dst in client.list_database_names():
        raise SystemExit(f"{dst} already exists; choose a new rehearsal name (never overwritten)")
    for c in client[src].list_collection_names():
        docs = list(client[src][c].find())
        client[dst].create_collection(c)
        if docs:
            client[dst][c].insert_many(docs)
        for i in client[src][c].list_indexes():
            if i["name"] != "_id_":
                opts = {k: v for k, v in i.items() if k not in ("v", "key", "ns")}
                client[dst][c].create_index(list(i["key"].items()), **opts)


def verify(client, name, before, log):
    db = client[name]
    after = snapshot(db)
    untouched = {c: before[c] == after.get(c) for c in before if c not in ETL_META}
    state = db.etl_state.find_one({"_id": "state"})
    cur, prev = open_dataset(client, name, "current"), open_dataset(client, name, "previous")
    published = open_dataset(client, PUBLISHED)
    same_content = all(coll_hash(cur[c])[0] == coll_hash(published[c])[0] for c in published.names())
    import dataset as fc_dataset                                    # Phase 4D gate must now accept the target
    fc_dataset.check_dataset(cur)
    checks = {
        "pre-existing 1.0.0 collections byte-identical": all(untouched.values()),
        "changed": [c for c, ok in untouched.items() if not ok],
        "state": (state["status"], state["layout"], state["etl_version"]),
        "current dataset_hash == published 1.1.0": cur.dataset_hash == published.dataset_hash,
        "current collections == published content": same_content,
        "previous is the 1.0.0 dataset": (prev.layout, prev.run_id, len(prev.names())),
        "previous resolves to the unversioned collections": all(prev.mapping[c] == c for c in prev.names()),
        "Phase 4D gate accepts current": True,
    }
    for k, v in checks.items():
        log(f"  {k}: {v}")
    if not (checks["pre-existing 1.0.0 collections byte-identical"] and checks["current dataset_hash == published 1.1.0"]
            and same_content and prev.layout == "legacy-unversioned"):
        raise SystemExit("VERIFICATION FAILED")
    return state


def rollback_cycle(client, name, legacy_hash, log):
    back = run_etl.rollback(name)
    cur = open_dataset(client, name)
    log(f"  rollback -> current run {back}, layout {cur.layout}, dataset_hash {cur.dataset_hash[:16]}")
    if cur.layout != "legacy-unversioned" or cur.dataset_hash != legacy_hash:
        raise SystemExit("ROLLBACK FAILED")
    fwd = run_etl.rollback(name)
    log(f"  roll forward -> current run {fwd}, layout {open_dataset(client, name).layout}")


def promote(client, name, log=print):
    db = client[name]
    state = db.etl_state.find_one({"_id": "state"})
    if state.get("current"):
        raise SystemExit(f"{name} is already on the versioned layout (current run {state['current_run_id']}); nothing to do")
    legacy_hash = state.get("dataset_hash")
    before = snapshot(db)
    log(f"{name}: legacy current run {state['current_run_id']} (1.0.0, {legacy_hash[:16]}); promoting 1.1.0 ...")
    result = run_etl.run("restocker_synthetic_v2", name, log=lambda *a: None)
    log(f"  ETL run {result['run_id']} SUCCESS, dataset_hash {result['dataset_hash'][:16]}")
    verify(client, name, before, log)
    return legacy_hash


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    client = MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000)
    try:
        if mode == "rehearse":
            copy_db(client, TARGET, REHEARSAL)
            if snapshot(client[REHEARSAL]) != snapshot(client[TARGET]):
                raise SystemExit("rehearsal copy differs from the original")
            print(f"copied {TARGET} -> {REHEARSAL} (identical)")
            legacy = promote(client, REHEARSAL)
            rollback_cycle(client, REHEARSAL, legacy, print)
            print("REHEARSAL PASSED")
        elif mode == "apply":
            if REHEARSAL not in client.list_database_names() or \
                    client[REHEARSAL].etl_state.find_one({"_id": "state"}).get("layout") != "versioned-v2":
                raise SystemExit("run the rehearsal first")
            promote(client, TARGET)
            print(f"PROMOTED. Rollback: backend/.venv/Scripts/python.exe -I etl/run_etl.py --rollback --target {TARGET}")
        else:
            raise SystemExit("usage: promote_analytics.py rehearse|apply")
    finally:
        client.close()


if __name__ == "__main__":
    main()
