"""RESTOCKER ETL: synthetic MySQL -> MongoDB analytics (full load).

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I etl/run_etl.py [--source restocker_synthetic_v2]
                                                       [--target restocker_synthetic_analytics]

    backend/.venv/Scripts/python.exe -I etl/run_etl.py --rollback [--target ...]

Flow: guards -> ownership + lock -> read-only consistent extraction ->
transform -> load into this run's versioned collections (ds_<run_id>__*) ->
validate -> source unchanged? -> promote with ONE atomic etl_state update
(pointer switch) -> etl_runs SUCCESS -> retention cleanup. Any failure before
the pointer switch: etl_runs FAILED, this run's collections dropped, the
active dataset untouched (etl_state is not written).
"""

import argparse
import hashlib
import json
import socket
import sys
import traceback
import uuid
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pymongo import MongoClient  # noqa: E402

import transform as tf  # noqa: E402
from checks import run_checks  # noqa: E402
from collections_spec import COLLECTIONS  # noqa: E402
from extract import SourceReader  # noqa: E402
from load import TargetStore, collection_hash, utcnow  # noqa: E402
from settings import (ETL_NAME, ETL_VERSION, SOURCE_DEFAULT, TARGET_DEFAULT, SafetyError,  # noqa: E402
                      check_source, check_target, mongo_uri)


class ValidationFailed(Exception):
    pass


REFERENCE = [("categories", "categories", tf.category), ("suppliers", "suppliers", tf.supplier),
             ("ngos", "ngos", tf.ngo),
             ("list_price_history", "list_price_history", tf.list_price)]
FACTS = [("sales_lines", "sales_lines", tf.sale_line), ("price_changes", "price_changes", tf.price_change),
         ("snapshots", "batch_daily_snapshots", tf.snapshot), ("outcomes", "batch_outcomes", tf.outcome)]


def load_all(reader, store, end_date, log):
    """Extract -> transform -> stage in dependency order:
    reference data, batches, batch facts, donations, daily demand."""
    for dataset, collection, fn in REFERENCE:
        for rows in reader.stream(dataset):
            store.insert(collection, [fn(r) for r in rows])
    for rows in reader.stream("products"):
        store.insert("products", [tf.product(r) for r in rows])
        store.insert("product_final_state", [tf.product_final(r, end_date) for r in rows])
    for rows in reader.stream("batches"):
        store.insert("batches", [tf.batch(r) for r in rows])
        store.insert("batch_final_state", [tf.batch_final(r, end_date) for r in rows])
    for dataset, collection, fn in FACTS:
        for rows in reader.stream(dataset):
            store.insert(collection, [fn(r) for r in rows])
        log(f"  staged {collection}")
    donations = []
    for rows in reader.stream("donations"):
        docs = [tf.donation(r) for r in rows]
        donations += docs
        store.insert("donations", docs)
        store.insert("donation_events", [e for r in rows for e in tf.donation_events(r)])
    store.insert("ngo_donation_analytics", tf.ngo_analytics(donations))
    for rows in reader.stream("daily_demand"):
        store.insert("demand_observed", [tf.demand_observed(r) for r in rows])
        store.insert("demand_ground_truth", [tf.demand_truth(r) for r in rows])
    store.ensure_all_staged()


def watermarks(reader):
    """High-water marks of append-only source tables (recorded for future incremental loads)."""
    w = reader.rows("""SELECT (SELECT MAX(sale_line_id) FROM sale) AS sale_line_id,
                              (SELECT MAX(change_id) FROM price_change) AS change_id,
                              (SELECT MAX(snapshot_date) FROM synthetic_batch_daily_snapshot) AS snapshot_date""")[0]
    w["snapshot_date"] = tf.day(w["snapshot_date"])
    return w


def run(source=SOURCE_DEFAULT, target=TARGET_DEFAULT, log=print, _fail_hook=None):
    check_source(source)
    check_target(target)
    if source == target:
        raise SafetyError("source and target must differ")
    run_id = utcnow().strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]
    client = MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000)
    store = TargetStore(client, target, run_id)
    runs = store.db.etl_runs
    reader = None
    promoted = False
    try:
        store.ensure_owned()
        store.acquire_lock()
        runs.insert_one({"_id": run_id, "etl": ETL_NAME, "etl_version": ETL_VERSION, "status": "RUNNING",
                         "started_at": utcnow(), "source_mysql_db": source, "target_mongo_db": target,
                         "mode": "full_load", "host": socket.gethostname()})
        log(f"ETL {run_id}: {source} (MySQL, read-only) -> {target} (MongoDB)")
        reader = SourceReader(source)
        meta = reader.generator_meta()
        source_fp_before = reader.fingerprint()
        source_counts = reader.table_counts()
        load_all(reader, store, date.fromisoformat(meta["end_date"]), log)
        if _fail_hook:
            _fail_hook(store)                          # test hook: runs after loading, before validation
        checks = run_checks(store, reader, source_counts)
        failed = [c for c in checks if not c["passed"]]
        if failed:
            raise ValidationFailed("; ".join(f"{c['check']} ({c['violation_count']})" for c in failed))
        source_fp_after = reader.fingerprint()
        if source_fp_after != source_fp_before:
            raise ValidationFailed("source database changed during extraction")
        manifest = {}
        for collection, spec in COLLECTIONS.items():
            digest, count = collection_hash(store.staging(collection))
            manifest[collection] = {"physical": store.physical(collection), "count": count, "sha256": digest,
                                    "safety": spec["safety"], "source": spec["source"],
                                    "description": spec["description"],
                                    **({"availability": spec["availability"]} if "availability" in spec else {})}
        dataset_hash = hashlib.sha256(
            json.dumps({c: m["sha256"] for c, m in manifest.items()}, sort_keys=True).encode()).hexdigest()
        run_record = {
            "status": "SUCCESS", "source_generator": meta,
            "source_fingerprint": source_fp_before, "source_counts": source_counts,
            "collections": {c: {"count": m["count"], "sha256": m["sha256"]} for c, m in manifest.items()},
            "dataset_hash": dataset_hash, "checks": checks,
            # Append-only tables: high-water marks recorded for future incremental loads.
            "watermarks": watermarks(reader)}
        # THE promotion: one atomic etl_state write switches the whole dataset.
        store.promote(manifest, {"source_mysql_db": source, "source_generator": meta, "dataset_hash": dataset_hash,
                                 "etl_version": ETL_VERSION})
        promoted = True
        runs.update_one({"_id": run_id}, {"$set": {**run_record, "finished_at": utcnow()}})
        try:
            dropped = store.drop_unreferenced()        # retention: keep current + previous only
            runs.update_one({"_id": run_id}, {"$set": {"retention_dropped": len(dropped)}})
        except Exception as cleanup_error:  # noqa: BLE001  (the promoted dataset is already valid)
            runs.update_one({"_id": run_id}, {"$set": {"retention_error": f"{type(cleanup_error).__name__}"}})
        log(f"ETL {run_id}: SUCCESS dataset_hash={dataset_hash}")
        return {"run_id": run_id, "status": "SUCCESS", "dataset_hash": dataset_hash, "manifest": manifest,
                "checks": checks}
    except Exception as error:
        if promoted:                                   # cannot happen today; never undo a promotion
            raise
        try:
            runs.update_one({"_id": run_id}, {"$set": {"status": "FAILED", "finished_at": utcnow(),
                                                       "error": f"{type(error).__name__}: {error}"[:2000]}})
            store.drop_own()                           # never drops a collection etl_state references
        except Exception as secondary:  # noqa: BLE001
            log(f"ETL {run_id}: could not record failure ({type(secondary).__name__}); original error follows")
        raise
    finally:
        if reader is not None:
            reader.close()
        try:
            store.release_lock()
        finally:
            client.close()


def rollback(target=TARGET_DEFAULT):
    """Make the previous dataset current again (one atomic pointer swap, under the lock)."""
    check_target(target)
    client = MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000)
    store = TargetStore(client, target, "rollback_" + uuid.uuid4().hex[:8])
    try:
        store.ensure_owned()
        store.acquire_lock()
        return store.rollback()
    finally:
        try:
            store.release_lock()
        finally:
            client.close()


def main():
    parser = argparse.ArgumentParser(description="RESTOCKER synthetic MySQL -> MongoDB ETL (full load)")
    parser.add_argument("--source", default=SOURCE_DEFAULT)
    parser.add_argument("--target", default=TARGET_DEFAULT)
    parser.add_argument("--rollback", action="store_true", help="make the previous dataset current again")
    args = parser.parse_args()
    if args.rollback:
        try:
            print(f"ROLLED BACK: current dataset is now run {rollback(args.target)}")
        except SafetyError as error:
            print(f"REFUSED: {error}")
            sys.exit(2)
        return
    try:
        result = run(args.source, args.target)
    except SafetyError as error:
        print(f"REFUSED: {error}")
        sys.exit(2)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    for c in result["checks"]:
        print(f"  {'PASS' if c['passed'] else 'FAIL'}  {c['check']}")
    for name, m in result["manifest"].items():
        print(f"  {name:<24} {m['count']:>7}  {m['safety']:<15} {m['sha256'][:16]}")
    print(f"run_id: {result['run_id']}\ndataset_hash: {result['dataset_hash']}\nSTATUS: {result['status']}")


if __name__ == "__main__":
    main()
