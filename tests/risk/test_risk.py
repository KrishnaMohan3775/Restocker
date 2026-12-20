"""Batch unsold-risk tests (Phase 4E.1). Synthetic data only.

Usage (repository root):
    backend/.venv/Scripts/python.exe -I tests/risk/test_risk.py restocker_test_risk_<name> [--etl-target restocker_test_etl_4d1]

Reads an existing ETL 1.1.0 dataset (default restocker_test_etl_4d1). Writes only to the NEW
MongoDB databases restocker_test_risk_<name>, restocker_test_risk_<name>_x and a 1.0.0-layout
fixture restocker_test_etl_risk_<name>_legacy (to prove legacy datasets are refused).
"""
import hashlib
import inspect
import json
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ml" / "risk"))
sys.path.insert(0, str(REPO / "etl"))

from pymongo import MongoClient  # noqa: E402
from pymongo.errors import DuplicateKeyError  # noqa: E402

import risk_data  # noqa: E402
import risk_features as rf  # noqa: E402
import risk_pipeline as rp  # noqa: E402
import run_risk  # noqa: E402
from risk_metrics import best_f1_threshold, classification_metrics  # noqa: E402
from risk_models import CategoryPrior, RiskModel  # noqa: E402
from risk_store import RiskStore, RiskStoreError, check_risk_db  # noqa: E402
from settings import mongo_uri  # noqa: E402

BASE, ETL = None, "restocker_test_etl_4d1"
D = {}
_C = []


def mongo():
    if not _C:
        _C.append(MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000))
    return _C[0]


def db_hash(name):
    h = hashlib.sha256()
    db = mongo()[name]
    for coll in sorted(db.list_collection_names()):
        for doc in db[coll].find({}, sort=[("_id", 1)]):
            h.update(json.dumps(doc, sort_keys=True, default=str).encode())
    return h.hexdigest()


def legacy_fixture(name):
    """A NEW scratch database in the ETL 1.0.0 (legacy, unversioned) layout: products still carry the
    end-of-simulation price. The dataset gates must refuse it."""
    db = mongo()[name]
    assert name not in mongo().list_database_names(), f"{name} exists"
    db.etl_state.insert_one({"_id": "state", "owner": "restocker-etl", "status": "COMPLETE",
                             "current_run_id": "legacy_fixture", "dataset_hash": "legacy", "etl_version": "1.0.0"})
    db.products.insert_one({"_id": 1, "product_id": 1, "name": "fixture", "list_price_at_simulation_end": 1.0})
    db.demand_observed.insert_one({"_id": "1:2026-01-01", "product_id": 1, "fulfilled_qty": 1})
    return name


def setUpModule():
    D["inputs"], D["labels"], D["prov"], D["end"] = risk_data.load(mongo(), ETL)
    D["feat"] = rf.build(D["inputs"])
    D["lab"] = rp.eligible_labels(D["labels"], D["end"])


class TestTargetAndFeatures(unittest.TestCase):
    def test_01_target_definition_and_label_separation(self):
        lab, labels, end = D["lab"], D["labels"], D["end"]
        full = lab.merge(labels, on="batch_id", suffixes=("", "_src"))
        self.assertTrue((full["y"] == (full["qty_not_sold"] > 0).astype(int)).all())          # not-sold definition
        self.assertTrue((full["y"] == full["unsold_risk_label"].astype(int)).all())          # unchanged source label
        waste = full["waste_label_src"].astype(bool)
        self.assertTrue((full.loc[waste, "y"] == 1).all())                                   # waste => unsold
        donated_only = (full["y"] == 1) & ~waste
        self.assertGreater(int(donated_only.sum()), 0)                                       # unsold but not waste
        self.assertTrue((full.loc[donated_only, "qty_donated"] > 0).all())
        self.assertTrue((full["qty_received"] == full["qty_sold"] + full["qty_donated"] + full["qty_expired_unsold"]).all())
        self.assertTrue(full["is_perishable"].astype(bool).all() and full["is_final"].astype(bool).all())
        self.assertTrue((full["expiry_date"] <= end).all())
        # excluded: labelled batches expiring after the end are all sold out (outcome-dependent selection)
        late = labels[labels["unsold_risk_label"].notna() & (labels["expiry_date"] > end)]
        self.assertTrue(len(late) > 0 and (late["unsold_risk_label"].astype(int) == 0).all())
        self.assertFalse(set(late["batch_id"]) & set(lab["batch_id"]))
        self.assertFalse(set(labels.loc[labels["outcome"] == "OPEN", "batch_id"]) & set(lab["batch_id"]))

    def test_02_features_available_at_prediction_time(self):
        f = D["feat"]
        self.assertTrue((f["prediction_at"] == f["received_date"] + pd.Timedelta(hours=8, minutes=55)).all())
        self.assertTrue((f["info_max_at"] <= f["prediction_at"]).all())
        self.assertFalse(set(rf.FEATURES) & rf.FORBIDDEN)
        self.assertFalse({"risk", "risk_score", "score"} & set(D["inputs"].snapshots.columns))   # 07:45 heuristic not loaded
        self.assertNotIn("labels", inspect.signature(rf.build).parameters)                       # labels never reach features
        bad = D["inputs"].snapshots.assign(risk_score=0.5)
        with self.assertRaises(ValueError):
            rf.build(risk_data.Inputs(D["inputs"].batches, bad, D["inputs"].price_changes,
                                      D["inputs"].observed, D["inputs"].products))
        own = f.merge(D["inputs"].batches, on="batch_id")
        self.assertTrue((own["qty_received_x"] == own["qty_received_y"]).all())

    def test_03_future_data_cannot_change_features(self):
        cut = pd.Timestamp("2026-03-01")
        t_cut = cut + pd.Timedelta(hours=8, minutes=55)
        inp = D["inputs"]
        snaps, pcs, obs = inp.snapshots.copy(), inp.price_changes.copy(), inp.observed.copy()
        m = snaps["state_at"] > t_cut
        snaps.loc[m, ["qty_available", "qty_remaining"]] = 99999
        snaps.loc[m, "current_price"] = 0.01
        pcs.loc[pcs["changed_at"] >= t_cut, "discount_percent"] = 99.0
        extra = pcs.iloc[[0]].assign(changed_at=t_cut + pd.Timedelta(minutes=1), product_id=1)  # a future markdown
        pcs = pd.concat([pcs, extra], ignore_index=True)
        mo = obs["date"] >= cut
        obs.loc[mo, ["fulfilled_qty", "transactions", "available_at_open"]] = 99999
        obs.loc[mo, "stockout"] = ~obs.loc[mo, "stockout"]
        corrupted = rf.build(risk_data.Inputs(inp.batches, snaps, pcs, obs, inp.products))
        keep = D["feat"]["prediction_at"] <= t_cut
        a = D["feat"][keep].reset_index(drop=True)
        b = corrupted[corrupted["batch_id"].isin(a["batch_id"])].reset_index(drop=True)
        self.assertGreater(len(a), 1000)
        pd.testing.assert_frame_equal(a, b)
        # sensitivity: information exactly at t (receipt-day 08:55 competitor stock) is used
        tgt = a[a["competing_batches"] > 0].iloc[0]
        s2 = inp.snapshots.copy()
        hit = (s2["product_id"] == tgt["product_id"]) & (s2["state_at"] == tgt["prediction_at"]) & (s2["batch_id"] != tgt["batch_id"])
        s2.loc[hit, "qty_available"] += 500
        changed = rf.build(risk_data.Inputs(inp.batches, s2, inp.price_changes, inp.observed, inp.products), [tgt["batch_id"]])
        self.assertNotEqual(changed["competing_qty_total"].iloc[0], tgt["competing_qty_total"])


class TestModelAndEvaluation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sp = rp.split(D["feat"], D["lab"], D["end"])
        cls.rep, cls.test, cls.model, cls.thr = rp.evaluate(D["feat"], D["lab"], D["end"], seed=11)

    def test_04_chronological_split(self):
        sp = self.sp
        self.assertTrue((sp["test"]["prediction_at"] >= sp["test_start"]).all())
        self.assertTrue((sp["pool"]["outcome_date"] < sp["test_start"]).all())       # labels known before any test prediction
        self.assertTrue((sp["pool"]["prediction_at"] < sp["test_start"]).all())
        self.assertTrue((sp["fit"]["outcome_date"] < sp["val_start"]).all())
        self.assertTrue((sp["val"]["prediction_at"] >= sp["val_start"]).all())
        ids = [set(sp[k]["batch_id"]) for k in ("fit", "val", "test")]
        self.assertFalse(ids[0] & ids[1] or ids[0] & ids[2] or ids[1] & ids[2])
        self.assertFalse(set(sp["excluded_unresolved"]["batch_id"]) & set(sp["pool"]["batch_id"]))
        self.assertEqual(sp["test_start"], D["end"] - pd.Timedelta(days=89))

    def test_05_class_imbalance_handled_inside_training_only(self):
        pool = self.sp["pool"]
        self.assertLess(pool["y"].mean(), 0.2)                                         # imbalanced target
        self.assertEqual(self.model.params["class_weight"], "balanced")
        self.assertEqual(sum(self.model.train_class_counts.values()), len(pool))        # no resampling
        self.assertEqual(self.model.train_class_counts, {0: int((pool["y"] == 0).sum()), 1: int(pool["y"].sum())})
        flipped = self.test.assign(y=1 - self.test["y"])                                 # test labels never used
        np.testing.assert_array_equal(self.model.predict_proba(flipped), self.test["p_model"])
        base = CategoryPrior().fit(pool, pool["y"])
        np.testing.assert_array_equal(base.predict_proba(flipped), self.test["p_baseline"])
        self.assertIsNotNone(self.rep["model"]["at_selected_threshold"]["pr_auc"])

    def test_06_metric_calculations(self):
        y = [1, 0, 1, 0, 0, 1]
        p = [0.9, 0.8, 0.4, 0.3, 0.1, 0.7]
        m = classification_metrics(y, p, 0.5)
        self.assertEqual(m["confusion"], {"tp": 2, "fp": 1, "tn": 2, "fn": 1})
        self.assertAlmostEqual(m["precision"], 2 / 3)
        self.assertAlmostEqual(m["recall"], 2 / 3)
        self.assertAlmostEqual(m["f1"], 2 / 3)
        self.assertAlmostEqual(m["roc_auc"], 7 / 9)                                     # 7 of 9 pos/neg pairs ordered
        # average precision: ranks of positives 1, 3, 4 -> precisions 1/1, 2/3, 3/4
        self.assertAlmostEqual(m["pr_auc"], (1 / 1 + 2 / 3 + 3 / 4) / 3)
        self.assertAlmostEqual(m["brier"], np.mean((np.array(p) - np.array(y)) ** 2))
        one = classification_metrics([0, 0, 0], [0.1, 0.2, 0.9], 0.5)
        self.assertIsNone(one["roc_auc"])
        self.assertIsNone(one["pr_auc"])
        self.assertIsNone(one["recall"])
        none_pred = classification_metrics([1, 0], [0.1, 0.2], 0.5)
        self.assertIsNone(none_pred["precision"])
        self.assertEqual(none_pred["f1"], 0.0)
        with self.assertRaises(ValueError):
            classification_metrics([1, 0], [1.2, 0.1], 0.5)
        self.assertEqual(best_f1_threshold([0, 1, 1], [0.2, 0.6, 0.9]), 0.6)

    def test_07_probability_bounds(self):
        for col in ("p_model", "p_baseline"):
            self.assertTrue(self.test[col].between(0, 1).all())
        cur, info = rp.score_open(D["feat"], D["labels"], D["lab"], D["end"], seed=11, threshold=self.thr)
        self.assertTrue(len(cur) > 0 and cur["p_model"].between(0, 1).all())
        # trained only on labels resolved before the CALENDAR DAY of the earliest prediction
        self.assertLess(info["train_outcome_max"], cur["prediction_at"].min().normalize())
        self.assertEqual(info["label_cutoff"], cur["prediction_at"].min().normalize())

    def test_11_label_cutoff_excludes_same_day_outcomes(self):
        at = pd.Timestamp("2026-10-04 08:55")
        dates = pd.Series(pd.to_datetime(["2026-10-03", "2026-10-04", "2026-10-05"]))
        self.assertEqual(rp.labels_known_before(dates, at).tolist(), [True, False, False])   # before / same day / after
        self.assertEqual(rp.labels_known_before(dates, pd.Timestamp("2026-10-04 00:00")).tolist(), [True, False, False])
        # end to end: a synthetic label resolved on the cutoff day must not reach the scoring model
        cur_ids = set(D["labels"].loc[(D["labels"]["outcome"] == "OPEN") & D["labels"]["is_perishable"].astype(bool),
                                      "batch_id"])
        first = D["feat"][D["feat"]["batch_id"].isin(cur_ids)]["prediction_at"].min()
        lab = D["lab"].copy()
        same_day = lab["outcome_date"] == first.normalize()
        self.assertGreater(int(same_day.sum()), 0, "dataset must contain same-day outcomes for this check")
        _, info = rp.score_open(D["feat"], D["labels"], lab, D["end"], seed=11)
        known = lab[lab["outcome_date"] < first.normalize()]
        self.assertEqual(info["train_rows"], int(known["batch_id"].isin(D["feat"]["batch_id"]).sum()))

    def test_08_reproducible_with_fixed_seed(self):
        _, again, _, thr2 = rp.evaluate(D["feat"], D["lab"], D["end"], seed=11)
        np.testing.assert_array_equal(again["p_model"].to_numpy(), self.test["p_model"].to_numpy())
        self.assertEqual(thr2, self.thr)
        cfg = {"seed": 11}
        self.assertEqual(run_risk.run_id_for(D["prov"], cfg), run_risk.run_id_for(D["prov"], cfg))
        self.assertNotEqual(run_risk.run_id_for(D["prov"], cfg), run_risk.run_id_for(D["prov"], {"seed": 12}))


class TestPersistence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing = set(mongo().list_database_names())
        for n in (BASE, BASE + "_x"):
            if n in existing:
                raise unittest.SkipTest(f"{n} exists; choose a new name")
        cls.etl_before = db_hash(ETL)
        cls.r1 = run_risk.run(ETL, BASE, client=mongo(), log=lambda *a: None)

    def test_09_persistence_schema_and_duplicate_prevention(self):
        db = mongo()[BASE]
        n = db.batch_risk_predictions.count_documents({})
        self.assertEqual(n, self.r1["summary"]["records"])
        keys = {"_id", "risk_run_id", "batch_id", "product_id", "prediction_at", "risk_probability", "decision_threshold",
                "predicted_unsold", "prediction_set", "target", "model_id", "model_version", "generated_at",
                "synthetic", "dataset", "provenance"}
        for d in db.batch_risk_predictions.find():
            self.assertEqual(set(d), keys)
            self.assertTrue(0 <= d["risk_probability"] <= 1)
            self.assertNotIn("y", d)                                                        # labels not in predictions
        r2 = run_risk.run(ETL, BASE, client=mongo(), log=lambda *a: None)
        self.assertEqual((r2["run_id"], r2["writes"]["predictions"]["inserted"]), (self.r1["run_id"], 0))
        self.assertEqual(db.batch_risk_predictions.count_documents({}), n)
        dup = db.batch_risk_predictions.find_one()
        dup["_id"] = "other-id-same-key"
        with self.assertRaises(DuplicateKeyError):                                         # unique (dataset, batch, time, model, version)
            db.batch_risk_predictions.insert_one(dup)
        changed = db.batch_risk_predictions.find_one()
        changed["risk_probability"] = 0.123
        with self.assertRaises(RiskStoreError):
            RiskStore(mongo(), BASE).write("batch_risk_predictions", [changed], compare=("risk_probability",))
        ev = db.risk_evaluations.find_one()
        self.assertEqual(len(ev["test_predictions"]), self.r1["summary"]["out_of_time_records"])
        self.assertEqual(db_hash(ETL), self.etl_before)                                    # dataset (incl. risk_score) untouched

    def test_10_safe_dataset_selection_and_provenance(self):
        legacy = legacy_fixture(BASE.replace("restocker_test_risk_", "restocker_test_etl_risk_") + "_legacy")
        with self.assertRaises(risk_data.UnsafeDataset):
            risk_data.load(mongo(), legacy)                                                   # legacy 1.0.0 refused
        for bad in ("restocker", "restocker_analytics", "restocker_synthetic_forecasts", "restocker_synthetic_analytics", ""):
            with self.assertRaises(RiskStoreError):
                check_risk_db(bad)
        for owned_elsewhere in (ETL, "restocker_synthetic_forecasts_x"):
            with self.assertRaises(RiskStoreError):
                RiskStore(mongo(), owned_elsewhere)
        foreign = mongo()[BASE + "_x"]
        foreign.other.insert_one({"_id": 1})
        with self.assertRaises(RiskStoreError):
            RiskStore(mongo(), BASE + "_x")
        state = mongo()[ETL].etl_state.find_one()
        for d in mongo()[BASE].batch_risk_predictions.find():
            self.assertIs(d["synthetic"], True)
            self.assertEqual((d["dataset"]["dataset_run_id"], d["dataset"]["dataset_hash"]),
                             (state["current_run_id"], state["dataset_hash"]))
            self.assertEqual(d["provenance"]["generator"]["content_hash"], state["current"]["source_generator"]["content_hash"])
            self.assertIn(d["prediction_set"], {"out_of_time_evaluation", "current_open_batches"})


def main():
    global BASE, ETL
    args = sys.argv[1:]
    if not args or not args[0].startswith("restocker_test_risk_"):
        sys.exit("usage: test_risk.py restocker_test_risk_<name> [--etl-target <ETL 1.1.0 db>]")
    BASE = args[0]
    if "--etl-target" in args:
        ETL = args[args.index("--etl-target") + 1]
    rest = [a for a in args[1:] if a not in ("--etl-target", ETL)]
    try:
        result = unittest.main(module=__name__, argv=[sys.argv[0], "-v"] + rest, exit=False).result
    finally:
        for c in _C:
            c.close()
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
