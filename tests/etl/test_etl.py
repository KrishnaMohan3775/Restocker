"""ETL tests (read-only MySQL source; new MongoDB scratch targets only).

Usage (repository root):
    backend/.venv/Scripts/python.exe -I tests/etl/test_etl.py restocker_test_etl_<base> [--source restocker_synthetic_t3_a]

Creates MongoDB databases <base>_a, _b, _p, _x, _v, _l (each must not exist;
no database is ever dropped). The MySQL sources (SOURCE, SOURCE2) are only read.
All dataset reads go through etl/reader.py (the shared consumer helper).
"""
import hashlib
import json
import sys
import unittest
from datetime import datetime, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "etl"))

from pymongo import ASCENDING, MongoClient, monitoring  # noqa: E402

import load  # noqa: E402
import run_etl  # noqa: E402
from collections_spec import (CLOSING_FIELDS, COLLECTIONS, DATASET_PREFIX, FEATURE_SAFE_CLASSES,  # noqa: E402
                              FORBIDDEN_IN_SAFE, OPENING_FIELDS)
from extract import SourceReader  # noqa: E402
from load import TargetStore, collection_hash  # noqa: E402
from reader import DatasetUnavailable, open_dataset  # noqa: E402
from settings import SafetyError, check_source, check_target, mongo_uri  # noqa: E402

BASE = None
SOURCE = "restocker_synthetic_t3_a"
SOURCE2 = "restocker_synthetic_t3_c"      # different seed -> a distinguishable second dataset
SUFFIXES = ("_a", "_b", "_p", "_x", "_v", "_l")
STATE = {}


def quiet(*_a, **_k):
    pass


_CLIENT = []


def mongo():
    """One shared client for the whole test run (closed in main)."""
    if not _CLIENT:
        _CLIENT.append(MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000))
    return _CLIENT[0]


def db_hash(client, name):
    """Read-only content hash of every collection of a MongoDB database."""
    digest = hashlib.sha256()
    db = client[name]
    for coll in sorted(db.list_collection_names()):
        digest.update(coll.encode())
        for doc in db[coll].find({}, sort=[("_id", ASCENDING)]):
            digest.update(json.dumps(doc, sort_keys=True, default=lambda v: str(v)).encode())
    return digest.hexdigest()


def source_fingerprint():
    reader = SourceReader(SOURCE)
    try:
        return reader.fingerprint(), reader.table_counts(), reader.rows(
            "SELECT COUNT(*) n FROM inventory_batch WHERE expiry_date IS NULL")[0]["n"]
    finally:
        reader.close()


class TestETL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        client = mongo()
        existing = set(client.list_database_names())
        for suffix in SUFFIXES:
            if BASE + suffix in existing:
                raise unittest.SkipTest(f"{BASE + suffix} already exists; choose a new base name")
        STATE["mongo_dbs_before"] = existing
        STATE["analytics_before"] = db_hash(client, "restocker_analytics")
        STATE["source_before"], STATE["source_counts"], STATE["null_expiry"] = source_fingerprint()
        STATE["a1"] = run_etl.run(SOURCE, BASE + "_a", log=quiet)
        STATE["b"] = run_etl.run(SOURCE, BASE + "_b", log=quiet)

    def db(self, suffix, which="current"):
        """The dataset as a consumer sees it (resolved through etl/reader.py)."""
        return open_dataset(mongo(), BASE + suffix, which)

    def raw(self, suffix):
        return mongo()[BASE + suffix]

    def hashes(self, dataset):
        return {c: collection_hash(dataset[c])[0] for c in dataset.names()}

    def ds_sets(self, suffix):
        return {n.split("__")[0] for n in self.raw(suffix).list_collection_names() if n.startswith(DATASET_PREFIX)}

    # 1 ------------------------------------------------------------------
    def test_01_extraction_counts(self):
        m, src = STATE["a1"]["manifest"], STATE["source_counts"]
        for coll, ds in {"categories": "categories", "products": "products", "ngos": "ngos", "batches": "batches",
                         "sales_lines": "sales_lines", "price_changes": "price_changes", "donations": "donations",
                         "batch_daily_snapshots": "snapshots", "demand_observed": "daily_demand",
                         "demand_ground_truth": "daily_demand", "batch_outcomes": "outcomes",
                         "batch_final_state": "batches", "list_price_history": "list_price_history",
                         "product_final_state": "products"}.items():
            with self.subTest(coll=coll):
                self.assertEqual(m[coll]["count"], src[ds])
        self.assertEqual(STATE["a1"]["status"], "SUCCESS")
        self.assertTrue(all(c["passed"] for c in STATE["a1"]["checks"]))

    # 2 ------------------------------------------------------------------
    def test_02_transformation_correctness(self):
        reader = SourceReader(SOURCE)
        try:
            src_sale = reader.rows("SELECT s.*, b.product_id FROM sale s JOIN inventory_batch b USING (batch_id) ORDER BY sale_line_id LIMIT 1")[0]
            src_ngo = reader.rows("SELECT * FROM ngo ORDER BY ngo_id LIMIT 1")[0]
            src_out = reader.rows("SELECT * FROM synthetic_batch_outcome WHERE unsold_risk_label = 1 ORDER BY batch_id LIMIT 1")
        finally:
            reader.close()
        db = self.db("_a")
        sale = db.sales_lines.find_one({"_id": src_sale["sale_line_id"]})
        self.assertEqual(sale["sale_id"], str(src_sale["sale_id"]))             # BIGINT -> string
        self.assertEqual(sale["unit_price"], float(src_sale["unit_price"]))
        self.assertEqual(sale["sold_at"], src_sale["sale_date"])               # timestamp preserved
        self.assertEqual(sale["sale_date"], datetime.combine(src_sale["sale_date"].date(), time()))
        self.assertEqual(sale["product_id"], src_sale["product_id"])
        ngo = db.ngos.find_one({"_id": src_ngo["ngo_id"]})
        expected = None if src_ngo["accepts_categories"] is None else json.loads(src_ngo["accepts_categories"])
        self.assertEqual((ngo["accepts_categories"], ngo["is_verified"]), (expected, bool(src_ngo["is_verified"])))
        if src_out:
            o = db.batch_outcomes.find_one({"_id": src_out[0]["batch_id"]})
            self.assertIs(o["labels"]["unsold_risk_label"], True)
            self.assertEqual(o["quantities"]["expired_unsold"], src_out[0]["qty_expired_unsold"])
            self.assertEqual(o["quantities"]["donated"], src_out[0]["qty_donated"])

    # 3 ------------------------------------------------------------------
    def test_03_referential_integrity(self):
        db = self.db("_a")
        batches = {d["_id"]: d["product_id"] for d in db.batches.find({}, {"product_id": 1})}
        products = {d["_id"] for d in db.products.find({}, {"_id": 1})}
        ngos = {d["_id"] for d in db.ngos.find({}, {"_id": 1})}
        self.assertTrue(all(batches.get(d["batch_id"]) == d["product_id"] for d in db.sales_lines.find()))
        self.assertTrue(set(batches.values()) <= products)
        self.assertTrue(all(d["batch_id"] in batches and d["ngo_id"] in ngos for d in db.donations.find()))
        self.assertTrue(all(d["batch_id"] in batches for d in db.batch_daily_snapshots.find({}, {"batch_id": 1})))
        self.assertEqual({d["_id"] for d in db.batch_outcomes.find({}, {"_id": 1})}, set(batches))

    # 4 ------------------------------------------------------------------
    def test_04_null_expiry_handling(self):
        db = self.db("_a")
        self.assertEqual(db.batches.count_documents({"expiry_date": None}), STATE["null_expiry"])
        self.assertEqual(db.batches.count_documents({"expiry_date": None, "is_perishable": True}), 0)
        self.assertEqual(db.batches.count_documents({"expiry_date": None, "shelf_life_days": {"$ne": None}}), 0)
        self.assertEqual(db.batch_daily_snapshots.count_documents(
            {"state.expiry_date": None, "state.days_to_expiry": {"$ne": None}}), 0)
        self.assertGreater(STATE["null_expiry"], 0)

    # 5 ------------------------------------------------------------------
    def test_05_dates_and_timestamps(self):
        db = self.db("_a")
        b = db.batches.find_one({"expiry_date": {"$ne": None}})
        for value in (b["received_date"], b["expiry_date"]):
            self.assertIsInstance(value, datetime)
            self.assertEqual(value.time(), time(0, 0))                          # date -> 00:00 UTC
        s = db.batch_daily_snapshots.find_one()
        self.assertEqual(s["state_at"].time(), time(8, 55))
        self.assertEqual(s["risk"]["known_at"].time(), time(7, 45))
        self.assertEqual(s["state_at"].date(), s["snapshot_date"].date())

    # 6 ------------------------------------------------------------------
    def test_06_rerun_no_duplicates(self):
        before = {c: self.db("_a")[c].count_documents({}) for c in COLLECTIONS}
        again = run_etl.run(SOURCE, BASE + "_a", log=quiet)
        ds, raw = self.db("_a"), self.raw("_a")
        self.assertEqual(ds.run_id, again["run_id"])
        self.assertEqual({c: ds[c].count_documents({}) for c in COLLECTIONS}, before)
        self.assertEqual(again["dataset_hash"], STATE["a1"]["dataset_hash"])
        self.assertEqual(raw.etl_runs.count_documents({"status": "SUCCESS"}), 2)
        self.assertEqual(self.db("_a", "previous").run_id, STATE["a1"]["run_id"])      # previous retained
        self.assertEqual(self.ds_sets("_a"), {f"ds_{STATE['a1']['run_id']}", f"ds_{again['run_id']}"})
        STATE["a2"] = again

    # 7 ------------------------------------------------------------------
    def test_07_full_load_reproducible(self):
        a, b = STATE["a1"]["manifest"], STATE["b"]["manifest"]
        self.assertEqual({c: (m["count"], m["sha256"]) for c, m in a.items()},
                         {c: (m["count"], m["sha256"]) for c, m in b.items()})
        self.assertEqual(STATE["a1"]["dataset_hash"], STATE["b"]["dataset_hash"])

    # 8 ------------------------------------------------------------------
    def test_08_failure_keeps_previous_dataset(self):
        raw = self.raw("_a")
        state_before = raw.etl_state.find_one()
        hashes_before = self.hashes(self.db("_a"))
        seen = {}

        def boom(store):
            seen["run_id"] = store.run_id
            raise RuntimeError("injected failure after loading")
        with self.assertRaises(RuntimeError):
            run_etl.run(SOURCE2, BASE + "_a", log=quiet, _fail_hook=boom)
        self.assertEqual(raw.etl_state.find_one(), state_before)                # etl_state not written at all
        self.assertEqual(self.hashes(self.db("_a")), hashes_before)
        self.assertIn("injected failure", raw.etl_runs.find_one({"_id": seen["run_id"]})["error"])
        self.assertNotIn(f"ds_{seen['run_id']}", self.ds_sets("_a"))            # own collections dropped
        self.assertEqual(raw.etl_lock.count_documents({}), 0)                  # lock released

    def test_09_failed_pointer_write_never_exposes_new_dataset(self):
        first = run_etl.run(SOURCE, BASE + "_p", log=quiet)
        raw = self.raw("_p")
        hashes_before = self.hashes(self.db("_p"))
        original = load.TargetStore.promote

        def concurrent_change(store, manifest, meta):       # etl_state changes right before the CAS
            raw.etl_state.update_one({"_id": "state"}, {"$set": {"current_run_id": "someone_else"}})
            try:
                return original(store, manifest, meta)
            finally:
                raw.etl_state.update_one({"_id": "state"}, {"$set": {"current_run_id": first["run_id"]}})
        load.TargetStore.promote = concurrent_change
        try:
            with self.assertRaises(SafetyError):
                run_etl.run(SOURCE2, BASE + "_p", log=quiet)
        finally:
            load.TargetStore.promote = original
        ds = self.db("_p")
        self.assertEqual((ds.run_id, self.hashes(ds)), (first["run_id"], hashes_before))
        self.assertEqual(self.ds_sets("_p"), {f"ds_{first['run_id']}"})          # failed set dropped
        self.assertEqual(raw.etl_runs.count_documents({"status": "FAILED"}), 1)

    def test_10_concurrent_run_refused_by_lock(self):
        holder = TargetStore(mongo(), BASE + "_a", "holder")
        holder.acquire_lock()
        try:
            with self.assertRaises(SafetyError):
                run_etl.run(SOURCE, BASE + "_a", log=quiet)
        finally:
            holder.release_lock()

    # 9-11 -----------------------------------------------------------------
    def test_11_source_and_analytics_preserved(self):
        fp, counts, _ = source_fingerprint()
        self.assertEqual((fp, counts), (STATE["source_before"], STATE["source_counts"]))
        client = mongo()
        self.assertEqual(db_hash(client, "restocker_analytics"), STATE["analytics_before"])
        new = set(client.list_database_names()) - STATE["mongo_dbs_before"]
        self.assertTrue(all(n.startswith(BASE) for n in new), new)          # writes only to test targets

    def test_12_target_and_source_isolation(self):
        for bad in ("restocker_analytics", "restocker_auth", "admin", "local", "config", "restocker",
                    "restocker_synthetic_v2", "other", ""):
            with self.subTest(target=bad):
                with self.assertRaises(SafetyError):
                    check_target(bad)
        for bad in ("restocker", "restocker_test", "restocker_verify", "other"):
            with self.subTest(source=bad):
                with self.assertRaises(SafetyError):
                    check_source(bad)
        unowned = mongo()[BASE + "_x"]
        unowned.foreign.insert_one({"_id": 1, "note": "not owned by the ETL"})
        with self.assertRaises(SafetyError):
            run_etl.run(SOURCE, BASE + "_x", log=quiet)
        self.assertEqual(sorted(unowned.list_collection_names()), ["foreign"])    # untouched

    # 12 -------------------------------------------------------------------
    def test_13_leakage_separation(self):
        db = self.db("_a")
        self.assertEqual(sorted(db.names()), sorted(COLLECTIONS))
        for coll, spec in COLLECTIONS.items():
            if spec["safety"] in FEATURE_SAFE_CLASSES:
                for doc in db[coll].find():
                    keys = set(doc) | {k for v in doc.values() if isinstance(v, dict) for k in v}
                    self.assertFalse(keys & FORBIDDEN_IN_SAFE, (coll, keys & FORBIDDEN_IN_SAFE))
        self.assertIsNone(db.demand_observed.find_one({"latent_demand": {"$exists": True}}))
        self.assertIsNone(db.batches.find_one({"$or": [{f: {"$exists": True}} for f in
                                                       ("qty_remaining", "status", "risk_score", "current_price")]}))
        snap = db.batch_daily_snapshots.find_one()
        self.assertNotIn("risk_score", snap["state"])                       # risk kept apart from the 08:55 state
        self.assertEqual(set(snap["risk"]), {"score", "known_at", "timestamp_source", "basis"})
        self.assertEqual(snap["risk"]["timestamp_source"], "rule")
        classes = {c: db.safety(c) for c in db.names()}
        self.assertEqual(classes["demand_ground_truth"], "evaluation_only")
        self.assertEqual(classes["batch_outcomes"], "outcome_label")
        self.assertEqual(classes["batch_final_state"], "final_state")

    # ---------------------------------------------------------------- Phase 4C corrections
    def test_14_readers_see_one_consistent_dataset_across_promotion(self):
        old = run_etl.run(SOURCE, BASE + "_v", log=quiet)
        pinned = self.db("_v")
        old_hashes = {c: m["sha256"] for c, m in old["manifest"].items()}
        self.assertEqual(self.hashes(pinned), old_hashes)
        original, seen = load.TargetStore.promote, {}

        def observe(store, manifest, meta):
            seen["before"] = self.db("_v")                  # a reader resolving just before the switch
            seen["before_hashes"] = self.hashes(seen["before"])
            result = original(store, manifest, meta)
            seen["after"] = self.db("_v")                   # ... and just after it
            return result
        load.TargetStore.promote = observe
        try:
            new = run_etl.run(SOURCE2, BASE + "_v", log=quiet)
        finally:
            load.TargetStore.promote = original
        new_hashes = {c: m["sha256"] for c, m in new["manifest"].items()}
        differing = [c for c in COLLECTIONS if old_hashes[c] != new_hashes[c]]
        self.assertGreaterEqual(len(differing), 8, "datasets must differ for this test to mean anything")
        self.assertEqual((seen["before"].run_id, seen["before_hashes"]), (old["run_id"], old_hashes))
        self.assertEqual((seen["after"].run_id, self.hashes(seen["after"])), (new["run_id"], new_hashes))
        self.assertEqual(self.hashes(pinned), old_hashes)   # a reader pinned before still sees ONLY the old set
        self.assertFalse(pinned.is_current())
        STATE["v_old"], STATE["v_new"] = old, new

    def test_15_promotion_is_one_pointer_update(self):
        events = []

        class Listener(monitoring.CommandListener):
            def started(self, event):
                name, cmd = event.command_name, event.command
                if name in ("insert", "update", "delete", "findAndModify") and cmd.get(name) == "etl_state":
                    events.append((name, len(cmd.get("updates", [])) if name == "update" else 1))
                if name == "renameCollection":
                    events.append(("renameCollection", 1))

            def succeeded(self, event):
                pass

            def failed(self, event):
                pass
        real = run_etl.MongoClient
        run_etl.MongoClient = lambda *a, **k: real(*a, event_listeners=[Listener()], **k)
        try:
            result = run_etl.run(SOURCE, BASE + "_a", log=quiet)     # existing target with a current dataset
        finally:
            run_etl.MongoClient = real
        self.assertEqual(events, [("update", 1)])                    # exactly one write, one statement, no renames
        self.assertEqual(self.db("_a").run_id, result["run_id"])
        # retention: current + previous kept, the older set dropped
        self.assertEqual(self.ds_sets("_a"), {f"ds_{STATE['a2']['run_id']}", f"ds_{result['run_id']}"})

    def test_16_rollback_is_one_pointer_swap(self):
        new, old = STATE["v_new"], STATE["v_old"]
        self.assertEqual(run_etl.rollback(BASE + "_v"), old["run_id"])
        ds = self.db("_v")
        self.assertEqual((ds.run_id, self.hashes(ds)),
                         (old["run_id"], {c: m["sha256"] for c, m in old["manifest"].items()}))
        self.assertEqual(run_etl.rollback(BASE + "_v"), new["run_id"])   # and forward again
        self.assertEqual(self.db("_v").run_id, new["run_id"])

    def test_17_final_product_price_is_not_a_reference_feature(self):
        ds = self.db("_a")
        self.assertEqual(ds.safety("products"), "reference")
        self.assertEqual(ds.safety("product_final_state"), "final_state")
        self.assertEqual(ds.products.count_documents({"$or": [{f: {"$exists": True}} for f in
                         ("list_price_at_simulation_end", "base_price", "price", "list_price")]}), 0)
        reader = SourceReader(SOURCE)
        try:
            src = {r["product_id"]: float(r["base_price"]) for r in reader.rows("SELECT product_id, base_price FROM product")}
        finally:
            reader.close()
        self.assertEqual({d["_id"]: d["list_price_at_simulation_end"] for d in ds.product_final_state.find()}, src)
        self.assertIn("list_price_at_simulation_end", FORBIDDEN_IN_SAFE)
        before = (ds.run_id, self.hashes(ds))

        def leak(store):           # a load that puts the final price into products is refused
            store.staging("products").update_many({}, {"$set": {"list_price_at_simulation_end": 1.0}})
        with self.assertRaises(run_etl.ValidationFailed):
            run_etl.run(SOURCE, BASE + "_a", log=quiet, _fail_hook=leak)
        after = self.db("_a")
        self.assertEqual((after.run_id, self.hashes(after)), before)

    def test_18_demand_opening_and_closing_availability(self):
        ds = self.db("_a")
        reader = SourceReader(SOURCE)
        try:
            day_sales = {(r["product_id"], r["d"]): r for r in reader.rows(
                """SELECT b.product_id, DATE(s.sale_date) d, MIN(s.sale_date) first_sale, MAX(s.sale_date) last_sale,
                          SUM(s.qty) qty FROM sale s JOIN inventory_batch b USING (batch_id) GROUP BY 1, 2""")}
            src = {(r["product_id"], r["sim_date"]): r for r in reader.rows("SELECT * FROM synthetic_daily_demand")}
        finally:
            reader.close()
        n = 0
        for doc in ds.demand_observed.find():
            key = (doc["product_id"], doc["date"].date())
            self.assertEqual(set(doc), {"_id", "product_id", "date", "opening", "closing"})
            self.assertEqual(set(doc["opening"]) - {"known_at", "timestamp_source"}, OPENING_FIELDS)
            self.assertEqual(set(doc["closing"]) - {"known_at", "timestamp_source"}, CLOSING_FIELDS)
            self.assertEqual(doc["opening"]["known_at"], datetime.combine(key[1], time(9)))
            self.assertEqual(doc["closing"]["known_at"], datetime.combine(key[1], time(21)))
            self.assertEqual(doc["opening"]["available_at_open"], src[key]["available_at_open"])
            self.assertEqual(doc["closing"]["fulfilled_qty"], src[key]["fulfilled_qty"])
            sales = day_sales.get(key)
            if sales:   # independent evidence from sale timestamps: trading happens between the two times
                n += 1
                self.assertGreaterEqual(sales["first_sale"], doc["opening"]["known_at"])
                self.assertLess(sales["last_sale"], doc["closing"]["known_at"])
                self.assertEqual(doc["closing"]["fulfilled_qty"], int(sales["qty"]))
        self.assertGreater(n, 0)
        meta = ds.entry["collections"]["demand_observed"]
        self.assertIn("availability", meta)
        self.assertIn("never features for day D", meta["description"])

    def test_19_legacy_dataset_kept_as_rollback_target(self):
        raw = self.raw("_l")
        raw.etl_state.insert_one({"_id": "state", "owner": "restocker-etl", "status": "COMPLETE",
                                  "current_run_id": "legacy_run", "dataset_hash": "legacy"})
        raw.products.insert_one({"_id": 1, "note": "legacy unversioned collection"})
        self.assertEqual(self.db("_l").mapping, {"products": "products"})          # reader understands legacy
        result = run_etl.run(SOURCE, BASE + "_l", log=quiet)
        prev = self.db("_l", "previous")
        self.assertEqual((prev.run_id, prev.layout, prev.mapping),
                         ("legacy_run", "legacy-unversioned", {"products": "products"}))
        self.assertEqual(list(raw.products.find()), [{"_id": 1, "note": "legacy unversioned collection"}])
        self.assertEqual(self.db("_l").run_id, result["run_id"])
        with self.assertRaises(DatasetUnavailable):
            open_dataset(mongo(), BASE + "_x")                                    # unowned target


def main():
    global BASE, SOURCE
    args = sys.argv[1:]
    if not args or not args[0].startswith("restocker_test_etl_"):
        sys.exit("usage: test_etl.py restocker_test_etl_<base> [--source <synthetic db>]")
    BASE = args[0]
    if "--source" in args:
        SOURCE = args[args.index("--source") + 1]
    rest = [a for a in args[1:] if a not in ("--source", SOURCE)]
    try:
        result = unittest.main(module=__name__, argv=[sys.argv[0], "-v"] + rest, exit=False).result
    finally:
        for client in _CLIENT:
            client.close()
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
