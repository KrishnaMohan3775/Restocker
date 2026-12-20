"""Demand-forecasting tests (Phase 4D.1). Synthetic data only.

Usage (repository root):
    backend/.venv/Scripts/python.exe -I tests/forecasting/test_forecasting.py restocker_test_fc_<name>

Unit tests use small in-memory panels. Integration tests create two NEW scratch
databases: MongoDB forecast db restocker_test_fc_<name>[_x] and a 1.1.0 ETL
target restocker_test_etl_fc_<name> loaded from restocker_synthetic_t3_a
(read-only source), plus <ETL target>_legacy (a 1.0.0-layout fixture). Nothing is dropped.
"""
import inspect
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ml" / "forecasting"))
sys.path.insert(0, str(REPO / "etl"))

from pymongo import MongoClient  # noqa: E402
from pymongo.errors import DuplicateKeyError  # noqa: E402

import dataset  # noqa: E402
import features as fx  # noqa: E402
import pipeline  # noqa: E402
import run_etl  # noqa: E402
import run_forecast  # noqa: E402
from metrics import metrics  # noqa: E402
from models import DemandModel, seasonal_naive  # noqa: E402
from settings import mongo_uri  # noqa: E402
from store import ForecastStore, ForecastStoreError, check_forecast_db  # noqa: E402

BASE = None
DAY = pd.Timedelta(days=1)
_CLIENT = []


def mongo():
    if not _CLIENT:
        _CLIENT.append(MongoClient(mongo_uri(), serverSelectionTimeoutMS=5000))
    return _CLIENT[0]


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


def panel(products=(1, 2, 3), days=150, start="2025-01-01", seed=0, starts=None):
    """Synthetic panel with weekly seasonality, stockouts and censored sales."""
    rng = np.random.default_rng(seed)
    obs, truth = [], []
    for p in products:
        first = pd.Timestamp(start) + (starts or {}).get(p, 0) * DAY
        for i in range(days - (starts or {}).get(p, 0)):
            d = first + i * DAY
            lam = (8 + 4 * p) * (1 + 0.4 * np.sin(2 * np.pi * d.day_of_week / 7))
            latent = int(rng.poisson(lam))
            avail = max(0, latent + int(rng.integers(-4, 12)))
            sold = min(latent, avail)
            price = 10.0 + p
            obs.append({"product_id": p, "date": d, "open_known_at": d + pd.Timedelta(hours=9),
                        "available_at_open": avail, "price_at_open": price, "list_price_at_open": price,
                        "close_known_at": d + pd.Timedelta(hours=21), "fulfilled_qty": sold,
                        "stockout": latent > avail, "transactions": max(1, sold // 3)})
            truth.append({"product_id": p, "date": d, "latent_demand": latent})
    prods = pd.DataFrame([{"product_id": p, "category_id": p % 2 + 1, "is_perishable": p % 2 == 0,
                           "shelf_life_days": 7.0 if p % 2 == 0 else None, "unit_cost": 5.0 + p,
                           "unit_weight_kg": 0.5, "supplier_lead_time_days": 2, "reorder_level": 10}
                          for p in sorted(set(products) | set((starts or {}).keys()))])
    return dataset.prepare(pd.DataFrame(obs)), dataset.prepare(pd.DataFrame(truth)), prods


def frame_at(f, origin):
    return f[f["origin"] == origin].sort_values(["product_id", "target_date"]).reset_index(drop=True)


class TestFeatures(unittest.TestCase):
    def test_01_lag_and_rolling_correctness(self):
        obs, _, prods = panel(products=(1,), days=60)
        obs["fulfilled_qty"] = np.arange(len(obs))                 # value == day index: easy to check
        obs["price_at_open"] = 100.0 + np.arange(len(obs))
        start = obs["date"].min()
        origin = start + 40 * DAY                                  # forecast issued at 00:00 of day 40
        f = frame_at(fx.build(obs, prods, [origin]), origin)
        self.assertEqual(list(f["horizon"]), list(range(1, 8)))
        row = f.iloc[0]
        for k in range(1, 8):
            self.assertEqual(row[f"lag_{k}"], 40 - k)              # lag_k = day T-k
        self.assertAlmostEqual(row["mean_7"], np.mean(range(33, 40)))
        self.assertAlmostEqual(row["mean_28"], np.mean(range(12, 40)))
        self.assertEqual(row["history_days"], 40)                  # days 0..39 observed before T
        self.assertEqual(row["price_last"], 139.0)                 # opening price of T-1, never of T
        for _, r in f.iterrows():
            d = (r["target_date"] - start).days
            self.assertEqual(r["same_dow_lag_1w"], d - 7)          # D-7 (always <= T-1 for h <= 7)
            self.assertEqual(r["same_dow_lag_2w"], d - 14)
            self.assertAlmostEqual(r["same_dow_mean_4w"], np.mean([d - 7, d - 14, d - 21, d - 28]))
            self.assertEqual(r["dow"], r["target_date"].day_of_week)
            self.assertLessEqual(d - 7, 39)

    def test_02_no_current_day_or_future_leakage(self):
        obs, _, prods = panel(days=90)
        origin = obs["date"].min() + 60 * DAY
        base = frame_at(fx.build(obs, prods, [origin]), origin)
        future = obs.copy()
        m = future["date"] >= origin                                # the forecast day itself and later
        future.loc[m, "fulfilled_qty"] = future.loc[m, "fulfilled_qty"] * 100 + 7
        future.loc[m, "stockout"] = ~future.loc[m, "stockout"]
        future.loc[m, "transactions"] = 999
        future.loc[m, "price_at_open"] = 0.01
        future.loc[m, "list_price_at_open"] = 999.0
        future.loc[m, "available_at_open"] = 0
        pd.testing.assert_frame_equal(frame_at(fx.build(future, prods, [origin]), origin), base)
        # sensitivity check: changing the last day BEFORE the origin must change features
        prev = obs.copy()
        prev.loc[prev["date"] == origin - DAY, "fulfilled_qty"] += 50
        self.assertFalse(frame_at(fx.build(prev, prods, [origin]), origin).equals(base))

    def test_03_ground_truth_and_late_information_rejected(self):
        obs, truth, prods = panel(days=40)
        self.assertNotIn("truth", inspect.signature(fx.build).parameters)
        self.assertFalse(set(fx.FEATURES) & {"latent_demand", "unmet_demand", "fulfilled_qty", "stockout"})
        with self.assertRaises(ValueError):                                  # truth smuggled into inputs
            fx.build(obs.merge(truth, on=["product_id", "date"]), prods, [obs["date"].max()])
        late = obs.copy()
        late.loc[late.index[5], "close_known_at"] = late.loc[late.index[5], "date"] + pd.Timedelta(hours=30)
        with self.assertRaises(ValueError):                                  # known only after the next midnight
            fx.build(late, prods, [obs["date"].max()])
        with self.assertRaises(ValueError):                                  # origin must be before the day begins
            fx.build(obs, prods, [obs["date"].max() + pd.Timedelta(hours=9)])

    def test_04_short_and_missing_history(self):
        obs, truth, prods = panel(products=(1, 2), days=120, starts={2: 117})   # product 2: 3 days only
        prods = pd.concat([prods, prods.iloc[[0]].assign(product_id=9)], ignore_index=True)  # 9: no data
        origin = obs["date"].max() + DAY
        f = frame_at(fx.build(obs, prods, [origin]), origin)
        p2 = f[f["product_id"] == 2].iloc[0]
        self.assertEqual(p2["history_days"], 3)
        self.assertTrue(np.isnan(p2["lag_4"]) and np.isnan(p2["same_dow_lag_1w"]))
        pred, src = seasonal_naive(f[f["product_id"] == 2])               # horizons 1..7 of product 2
        self.assertTrue(np.isfinite(pred).all())
        # D-7 lies before its first observation for h=1..4 -> explicit fallback; h=5..7 have D-7 observed
        self.assertEqual(list(src), ["mean_7"] * 4 + ["same_dow_lag_1w"] * 3)
        model = DemandModel(max_iter=30)
        rows = pipeline.with_target(fx.build(obs, prods, pd.date_range(obs["date"].min() + DAY, obs["date"].max())), truth)
        tr = pipeline.train_set(rows, origin)
        model.fit(tr, tr["latent_demand"])
        self.assertTrue(np.isfinite(model.predict(f)).all())                # NaN features handled
        fc, fc_origin, ineligible, _ = pipeline.final_forecast(obs, truth, prods)
        self.assertEqual(fc_origin, origin)
        self.assertEqual(ineligible, [2, 9])                                 # < 7 days / no observations
        self.assertEqual(sorted(fc["product_id"].unique()), [1])
        self.assertEqual(sorted(fc["target_date"].unique()), list(pd.date_range(origin, periods=7)))


class TestModelAndEvaluation(unittest.TestCase):
    def test_05_chronological_split(self):
        obs, truth, prods = panel(days=150)
        bt, splits, eval_start, last = pipeline.backtest(obs, truth, prods, eval_days=28)
        self.assertEqual(eval_start, last - 27 * DAY)
        for s in splits:
            self.assertLess(s["train_target_max"], s["origin"])             # trained only on the past
            self.assertEqual(s["test_target_min"], s["origin"])
        self.assertEqual(splits[0]["train_target_max"], eval_start - DAY)
        self.assertEqual([s["origin"] for s in splits], list(pd.date_range(eval_start, last, freq="7D")))
        days = bt.groupby("product_id")["target_date"].apply(lambda x: sorted(x))
        for p, ds in days.items():                                          # every held-out day exactly once
            self.assertEqual(ds, list(pd.date_range(eval_start, last)))
        self.assertTrue((bt["origin"] <= bt["target_date"]).all())

    def test_06_baseline_and_model_execute(self):
        obs, truth, prods = panel(days=150)
        bt, _, _, _ = pipeline.backtest(obs, truth, prods, eval_days=28)
        for col in ("pred_model", "pred_baseline"):
            self.assertTrue(np.isfinite(bt[col]).all() and (bt[col] >= 0).all())
        has = bt["same_dow_lag_1w"].notna()
        np.testing.assert_array_equal(bt.loc[has, "pred_baseline"], bt.loc[has, "same_dow_lag_1w"])
        rep = pipeline.evaluate(bt)
        self.assertEqual(rep["overall"]["model"]["n"], len(bt))
        self.assertEqual(set(rep["by_product"]), {1, 2, 3})

    def test_07_metrics_and_zero_demand_wape(self):
        m = metrics([0, 2, 4], [1, 2, 1])
        self.assertAlmostEqual(m["mae"], 4 / 3)
        self.assertAlmostEqual(m["rmse"], np.sqrt(10 / 3))
        self.assertAlmostEqual(m["wape"], 4 / 6)                             # zero days still count in the numerator
        self.assertAlmostEqual(m["bias"], -2 / 3)
        z = metrics([0, 0, 0], [1, 0, 2])
        self.assertIsNone(z["wape"])                                         # undefined, not 0 and not inf
        self.assertAlmostEqual(z["mae"], 1.0)
        with self.assertRaises(ValueError):
            metrics([1, np.nan], [1, 1])

    def test_08_reproducible_with_fixed_seed(self):
        obs, truth, prods = panel(days=120)
        origin = obs["date"].max() + DAY
        rows = pipeline.with_target(fx.build(obs, prods, pd.date_range(obs["date"].min() + DAY, origin)), truth)
        tr = pipeline.train_set(rows, origin)
        a = DemandModel(seed=7).fit(tr, tr["latent_demand"]).predict(rows)
        b = DemandModel(seed=7).fit(tr, tr["latent_demand"]).predict(rows)
        np.testing.assert_array_equal(a, b)
        prov = {"dataset_run_id": "r", "dataset_hash": "h"}
        cfg = {"seed": 7}
        self.assertEqual(run_forecast.run_id_for(prov, origin, cfg), run_forecast.run_id_for(prov, origin, cfg))
        self.assertNotEqual(run_forecast.run_id_for(prov, origin, cfg), run_forecast.run_id_for(prov, origin, {"seed": 8}))


class TestIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fc_db, cls.etl_db = BASE, BASE.replace("restocker_test_fc_", "restocker_test_etl_fc_")
        existing = set(mongo().list_database_names())
        for n in (cls.fc_db, cls.fc_db + "_x", cls.etl_db, cls.etl_db + "_legacy"):
            if n in existing:
                raise unittest.SkipTest(f"{n} exists; choose a new name")
        run_etl.run("restocker_synthetic_t3_a", cls.etl_db, log=lambda *a, **k: None)
        cls.r1 = run_forecast.run(cls.etl_db, cls.fc_db, eval_days=5, client=mongo(), log=lambda *a: None)

    def test_09_dataset_gate(self):
        legacy = legacy_fixture(self.etl_db + "_legacy")                     # 1.0.0 layout, final price in products
        with self.assertRaises(dataset.UnsafeDataset):
            dataset.load(mongo(), legacy)
        obs, truth, prods, prov = dataset.load(mongo(), self.etl_db)
        self.assertNotIn("latent_demand", obs.columns)
        self.assertEqual(list(truth.columns), ["product_id", "date", "latent_demand"])
        self.assertNotIn("list_price_at_simulation_end", prods.columns)
        self.assertTrue(prov["synthetic"])

    def test_10_output_schema_and_provenance(self):
        db = mongo()[self.fc_db]
        run = db.forecast_runs.find_one({"_id": self.r1["run_id"]})
        self.assertEqual(run["status"], "COMPLETE")
        docs = list(db.demand_forecasts.find({"forecast_run_id": self.r1["run_id"]}))
        obs, _, prods, _ = dataset.load(mongo(), self.etl_db)
        observed = set(obs["product_id"])
        self.assertEqual(len(docs), len(observed) * 7 * 2)                  # 7 days x (model + baseline)
        self.assertEqual(sorted(run["ineligible_products"]), sorted(set(prods["product_id"]) - observed))
        keys = {"_id", "forecast_run_id", "product_id", "forecast_date", "origin_date", "horizon_days",
                "predicted_demand", "target", "model_id", "model_version", "generated_at", "dataset",
                "synthetic", "provenance"}
        state = mongo()[self.etl_db].etl_state.find_one()
        for d in docs:
            self.assertEqual(set(d), keys)
            self.assertIs(d["synthetic"], True)
            self.assertEqual(d["dataset"]["dataset_run_id"], state["current_run_id"])
            self.assertEqual(d["dataset"]["dataset_hash"], state["dataset_hash"])
            self.assertGreaterEqual(d["predicted_demand"], 0)
            self.assertEqual(d["forecast_date"], d["origin_date"] + (d["horizon_days"] - 1) * DAY)
            self.assertIn("SYNTHETIC", d["provenance"]["note"])
        self.assertEqual({d["model_id"] for d in docs}, {"hgb_poisson", "seasonal_naive"})
        ev = db.forecast_evaluations.find_one({"_id": self.r1["run_id"]})
        self.assertTrue(ev["synthetic"] and "SYNTHETIC" in ev["disclaimer"])

    def test_11_rerun_creates_no_duplicates_and_is_reproducible(self):
        db = mongo()[self.fc_db]
        before = db.demand_forecasts.count_documents({})
        gen_before = db.forecast_runs.find_one({"_id": self.r1["run_id"]})["generated_at"]
        r2 = run_forecast.run(self.etl_db, self.fc_db, eval_days=5, client=mongo(), log=lambda *a: None)
        self.assertEqual(r2["run_id"], self.r1["run_id"])
        self.assertEqual(r2["writes"]["forecasts"]["inserted"], 0)
        self.assertEqual(db.demand_forecasts.count_documents({}), before)
        self.assertEqual(db.forecast_runs.find_one({"_id": r2["run_id"]})["generated_at"], gen_before)
        dup = db.demand_forecasts.find_one()
        dup["_id"] = "another-id-same-key"
        with self.assertRaises(DuplicateKeyError):                         # unique (run, product, date, model)
            db.demand_forecasts.insert_one(dup)
        store = ForecastStore(mongo(), self.fc_db)
        changed = db.demand_forecasts.find_one()
        changed["predicted_demand"] += 1
        with self.assertRaises(ForecastStoreError):                        # a differing re-run is detected
            store.write("demand_forecasts", [changed], compare=("predicted_demand",))

    def test_12_forecast_db_guard(self):
        for bad in ("restocker_analytics", "restocker_synthetic_analytics", "restocker_test_etl_x", "restocker", ""):
            with self.assertRaises(ForecastStoreError):
                check_forecast_db(bad)
        foreign = mongo()[self.fc_db + "_x"]
        foreign.other.insert_one({"_id": 1})
        with self.assertRaises(ForecastStoreError):                        # existing, not owned
            ForecastStore(mongo(), self.fc_db + "_x")
        self.assertEqual(foreign.list_collection_names(), ["other"])


def main():
    global BASE
    if len(sys.argv) < 2 or not sys.argv[1].startswith("restocker_test_fc_"):
        sys.exit("usage: test_forecasting.py restocker_test_fc_<name>")
    BASE = sys.argv[1]
    try:
        result = unittest.main(module=__name__, argv=[sys.argv[0], "-v"] + sys.argv[2:], exit=False).result
    finally:
        for c in _CLIENT:
            c.close()
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
