"""Phase 4F.1 API tests: ML prediction endpoints, NGO map/filters, donation recommendations.

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I tests/api/test_phase4f.py restocker_test_<new_name> [-k pattern]

Creates NEW scratch databases only (each must not exist; nothing is dropped):
  MySQL   <name>                 built from the SQL files by the Phase 2/3 harness
  MongoDB <name>_auth            accounts (Phase 3 harness)
  MongoDB <name>_fc, <name>_risk copies of restocker_synthetic_forecasts / _risk (read-only sources)
The existing forecast, risk and ETL databases are only read.
"""
import hashlib
import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "api"))
import test_api as base  # noqa: E402  (Phase 3 harness: scratch MySQL + auth, AuthClient, fixtures)

NAME = None
SOURCES = {"fc": ("restocker_synthetic_forecasts", ("fc_state", "forecast_runs", "demand_forecasts")),
           "risk": ("restocker_synthetic_risk", ("risk_state", "risk_runs", "batch_risk_predictions"))}


def mongo():
    import extensions
    return extensions.mongo_client


def mongo_hash(db_name):
    h = hashlib.sha256()
    db = mongo()[db_name]
    for coll in sorted(db.list_collection_names()):
        for d in db[coll].find({}, sort=[("_id", 1)]):
            h.update(json.dumps(d, sort_keys=True, default=str).encode())
    return h.hexdigest()


def setup_ml_copies():
    import config
    existing = set(mongo().list_database_names())
    for key, (src, colls) in SOURCES.items():
        dst = f"{NAME}_{key}"
        if dst in existing:
            raise base.harness.SafetyStop(f"MongoDB database {dst} already exists")
        for c in colls:
            docs = list(mongo()[src][c].find())
            if docs:
                mongo()[dst][c].insert_many(docs)
    config.Config.FORECAST_DB_NAME = f"{NAME}_fc"
    config.Config.RISK_DB_NAME = f"{NAME}_risk"


def setup_fixtures():
    """NGOs with stored coordinates (in addition to harness NGOs 800-802, which have none)."""
    base.sql("""INSERT INTO ngo (ngo_id, name, capacity_kg_per_day, lat, lng, accepts_categories, is_verified) VALUES
                (810, 'TEST NGO Bakery Map', 20, 12.9715987, 77.5945627, JSON_ARRAY('Bakery'), 1),
                (811, 'TEST NGO zero capacity', 0, 13.0826802, 80.2707184, NULL, 1),
                (812, 'TEST NGO unverified map', 8, 19.0759837, 72.8776559, JSON_ARRAY('Dairy', 'Bakery'), 0)""")
    base.make_product(903, weight="1.000", category_id=2)                   # Bakery, 1 kg units


def ok(resp, status=200):
    assert resp.status_code == status, resp.get_data(as_text=True)
    return resp.get_json()


C = lambda: base.client  # noqa: E731
T = base.TOKENS


class Api(base.ApiTestCase):
    pass


# ================================================================ forecasts
class TestF_Forecasts(Api):
    def test_01_primary_model_by_default_with_provenance(self):
        body = ok(C().get("/api/forecasts/demand"))
        self.assertTrue(body["is_synthetic"])
        self.assertEqual(body["count"], 210)                                  # 30 products x 7 days
        self.assertEqual({r["model_id"] for r in body["data"]}, {"hgb_poisson"})
        stored = mongo()[f"{NAME}_fc"].forecast_runs.find_one()
        self.assertEqual(body["forecast_run"]["run_id"], stored["_id"])
        self.assertEqual(body["forecast_run"]["dataset"]["dataset_hash"], stored["dataset"]["dataset_hash"])
        self.assertIn("SYNTHETIC", body["forecast_run"]["note"])
        r = body["data"][0]
        self.assertEqual(set(r), {"product_id", "product_name", "forecast_date", "horizon_days", "predicted_demand",
                                  "target", "model_id", "model_version", "run_id", "is_synthetic"})
        self.assertTrue(all(x["is_synthetic"] for x in body["data"]))
        self.assertTrue(all(x["product_name"] for x in body["data"]))      # names from the synthetic dataset
        db = {(d["product_id"], d["forecast_date"].date().isoformat()): d["predicted_demand"]
              for d in mongo()[f"{NAME}_fc"].demand_forecasts.find({"model_id": "hgb_poisson"})}
        self.assertTrue(all(db[(x["product_id"], x["forecast_date"])] == x["predicted_demand"] for x in body["data"]))

    def test_02_baseline_only_when_requested(self):
        self.assertEqual({r["model_id"] for r in ok(C().get("/api/forecasts/demand?model=seasonal_naive"))["data"]},
                         {"seasonal_naive"})
        both = ok(C().get("/api/forecasts/demand?model=all"))
        self.assertEqual((both["count"], {r["model_id"] for r in both["data"]}), (420, {"hgb_poisson", "seasonal_naive"}))
        self.assertError(C().get("/api/forecasts/demand?model=xgboost"), 400, "model")

    def test_03_product_and_date_filters(self):
        body = ok(C().get("/api/forecasts/demand?product_id=4&from=2026-11-02&to=2026-11-03"))
        self.assertEqual([(r["product_id"], r["forecast_date"]) for r in body["data"]],
                         [(4, "2026-11-02"), (4, "2026-11-03")])
        empty = ok(C().get("/api/forecasts/demand?from=2030-01-01"))
        self.assertEqual((empty["count"], empty["message"]), (0, "No forecasts match the filters"))
        self.assertError(C().get("/api/forecasts/demand?from=2026-11-05&to=2026-11-01"), 400, "from")
        self.assertError(C().get("/api/forecasts/demand?from=11/02/2026"), 400, "date")

    def test_04_missing_forecast(self):
        import config
        self.assertError(C().get("/api/forecasts/demand?run_id=fc_doesnotexist"), 404, "no completed")
        saved = config.Config.FORECAST_DB_NAME
        config.Config.FORECAST_DB_NAME = f"{NAME}_fc_missing"               # never created (reads only)
        try:
            self.assertError(C().get("/api/forecasts/demand"), 404, "no completed demand forecast")
        finally:
            config.Config.FORECAST_DB_NAME = saved
        self.assertNotIn(f"{NAME}_fc_missing", mongo().list_database_names())

    def test_05_roles(self):
        self.assertEqual(C().get("/api/forecasts/demand", token=T["staff"]).status_code, 200)
        self.assertError(C().get("/api/forecasts/demand", token=T["ngo800"]), 403)
        self.assertError(C().get("/api/forecasts/demand", token=None), 401)


# ================================================================ risk
class TestR_Risk(Api):
    def test_01_current_uses_version_1_0_1_only(self):
        body = ok(C().get("/api/risk/batches"))
        self.assertTrue(body["is_synthetic"])
        rows = body["data"]
        stored = {d["batch_id"]: d for d in mongo()[f"{NAME}_risk"].batch_risk_predictions.find(
            {"prediction_set": "current_open_batches", "model_version": "hgb-unsold-risk-1.0.1"})}
        self.assertEqual(len(rows), 17)
        self.assertEqual({r["model_version"] for r in rows}, {"hgb-unsold-risk-1.0.1"})
        self.assertEqual({r["batch_id"]: r["risk_probability"] for r in rows},
                         {b: d["risk_probability"] for b, d in stored.items()})
        self.assertEqual(set(rows[0]), {"batch_id", "product_id", "prediction_at", "risk_probability",
                                        "decision_threshold", "predicted_unsold", "prediction_set", "model_id",
                                        "model_version", "run_id", "is_synthetic", "provenance"})
        self.assertTrue(all(0 <= r["risk_probability"] <= 1 for r in rows))
        self.assertEqual(rows, sorted(rows, key=lambda r: (-r["risk_probability"], r["batch_id"])))

    def test_02_superseded_1_0_0_never_current(self):
        coll = mongo()[f"{NAME}_risk"].batch_risk_predictions
        old = {d["batch_id"]: d["risk_probability"] for d in coll.find(
            {"prediction_set": "current_open_batches", "model_version": "hgb-unsold-risk-1.0.0"})}
        self.assertEqual(len(old), 17)                                       # the superseded records still exist
        body = ok(C().get("/api/risk/batches"))
        self.assertNotIn("hgb-unsold-risk-1.0.0", {r["model_version"] for r in body["data"]})
        changed = [b for b, p in old.items() if p != {r["batch_id"]: r["risk_probability"] for r in body["data"]}[b]]
        self.assertEqual(len(changed), 17)                                   # served values are the corrected ones
        self.assertIn("risk_16b7be669b194f1f59e1", body["selection"]["superseded_runs"])
        one = ok(C().get("/api/risk/batches?batch_id=3382"))["data"]
        self.assertEqual([(r["model_version"], r["risk_probability"]) for r in one],
                         [("hgb-unsold-risk-1.0.1", 0.468014)])

    def test_03_historical_evaluation_separate(self):
        ev = ok(C().get("/api/risk/batches?set=evaluation"))
        cur = ok(C().get("/api/risk/batches?set=current"))
        self.assertEqual(ev["count"], 337)
        self.assertEqual({(r["prediction_set"], r["model_version"]) for r in ev["data"]},
                         {("out_of_time_evaluation", "hgb-unsold-risk-1.0.0")})
        self.assertEqual({r["prediction_set"] for r in cur["data"]}, {"current_open_batches"})
        self.assertFalse({r["batch_id"] for r in ev["data"]} & {r["batch_id"] for r in cur["data"]})
        self.assertError(C().get("/api/risk/batches?set=all"), 400, "set")

    def test_04_filters(self):
        flagged = ok(C().get("/api/risk/batches?predicted_unsold=true"))["data"]
        self.assertEqual(sorted(r["batch_id"] for r in flagged), [3355, 3378, 3380, 3382])
        some = ok(C().get("/api/risk/batches"))["data"][0]
        by_product = ok(C().get(f"/api/risk/batches?product_id={some['product_id']}"))["data"]
        self.assertTrue(by_product and all(r["product_id"] == some["product_id"] for r in by_product))
        self.assertEqual(ok(C().get("/api/risk/batches?batch_id=999999"))["count"], 0)
        self.assertError(C().get("/api/risk/batches?predicted_unsold=maybe"), 400)

    def test_05_no_writes_anywhere(self):
        before_sql = base.sql("SELECT batch_id, risk_score, status, qty_reserved, current_price FROM inventory_batch ORDER BY batch_id")
        before = {k: mongo_hash(f"{NAME}_{k}") for k in SOURCES}
        for path in ("/api/risk/batches", "/api/risk/batches?set=evaluation", "/api/forecasts/demand?model=all"):
            ok(C().get(path))
        self.assertEqual(base.sql("SELECT batch_id, risk_score, status, qty_reserved, current_price FROM inventory_batch "
                                  "ORDER BY batch_id"), before_sql)          # operational risk_score untouched
        self.assertEqual({k: mongo_hash(f"{NAME}_{k}") for k in SOURCES}, before)

    def test_06_version_constant_matches_risk_module_and_roles(self):
        import routes_ml
        src = (REPO / "ml" / "risk" / "risk_models.py").read_text(encoding="utf-8")
        self.assertEqual(re.search(r'OPEN_SCORING_VERSION = "([^"]+)"', src).group(1), routes_ml.CURRENT_OPEN_RISK_VERSION)
        self.assertEqual(C().get("/api/risk/batches", token=T["staff"]).status_code, 200)
        self.assertError(C().get("/api/risk/batches", token=T["ngo800"]), 403)
        self.assertError(C().get("/api/risk/batches", token=None), 401)


# ================================================================ NGOs
class TestN_Ngos(Api):
    def test_01_real_database_coordinates(self):
        stored = {n: (la, lo) for n, la, lo in base.sql("SELECT ngo_id, lat, lng FROM ngo")}
        body = ok(C().get("/api/ngos/map"))
        self.assertEqual(body["coordinate_source"], "mysql ngo.lat/ngo.lng")
        for m in body["data"]:
            self.assertEqual((m["lat"], m["lng"]), tuple(float(x) for x in stored[m["ngo_id"]]))
        self.assertEqual({m["ngo_id"] for m in body["data"]}, {n for n, (la, lo) in stored.items() if la is not None and lo is not None})
        self.assertEqual({w["ngo_id"]: w["coordinate_issue"] for w in body["without_coordinates"]},
                         {800: "missing", 801: "missing", 802: "missing"})     # never substituted

    def test_02_invalid_coordinates(self):
        from routes_donations import coordinate_issue
        self.assertEqual([coordinate_issue(*c) for c in ((None, 1), (1, None), (91, 0), (0, -181), (12.5, 77.5))],
                         ["missing", "missing", "out_of_range", "out_of_range", None])
        with self.assertRaises(Exception):                                    # the database refuses invalid values
            base.sql("INSERT INTO ngo (ngo_id, name, lat, lng) VALUES (899, 'bad', 95, 10)")
        rows = {r["ngo_id"]: r for r in ok(C().get("/api/ngos"))["data"]}
        self.assertEqual((rows[800]["has_valid_coordinates"], rows[810]["has_valid_coordinates"]), (False, True))
        self.assertError(C().get("/api/ngos/map?bbox=1,2,3"), 400, "bbox")
        self.assertError(C().get("/api/ngos/map?bbox=20,0,10,5"), 400, "bbox")
        inside = ok(C().get("/api/ngos/map?bbox=12,77,14,81"))["data"]
        self.assertEqual({m["ngo_id"] for m in inside}, {810, 811})

    def test_03_category_and_verification_filters(self):
        bakery = {r["ngo_id"] for r in ok(C().get("/api/ngos?category=Bakery"))["data"]}
        expected = {r[0] for r in base.sql("""SELECT ngo_id FROM ngo WHERE accepts_categories IS NULL
                                                     OR JSON_CONTAINS(accepts_categories, JSON_QUOTE('Bakery'))""")}
        self.assertEqual(bakery, expected)
        self.assertNotIn(801, bakery)                                         # Dairy-only NGO
        self.assertError(C().get("/api/ngos?category=Weapons"), 400, "unknown category")
        unverified = {r["ngo_id"] for r in ok(C().get("/api/ngos?verified=false"))["data"]}
        self.assertEqual(unverified, {802, 812})
        eligible = {r["ngo_id"] for r in ok(C().get("/api/ngos?eligible=true"))["data"]}
        self.assertTrue({802, 811, 812}.isdisjoint(eligible) and {800, 801, 810} <= eligible)
        self.assertEqual({r["ngo_id"] for r in ok(C().get("/api/ngos?q=Bakery%20Map"))["data"]}, {810})
        self.assertError(C().get("/api/ngos?verified=yes"), 400)

    def test_04_capacity_and_details(self):
        base.make_batch(47001, 900, 3, expiry=4)
        base.make_pending(47901, 47001, 3, ngo_id=800, pickup=0)              # 3 x 1 kg booked for today
        row = {r["ngo_id"]: r for r in ok(C().get("/api/ngos"))["data"]}[800]
        self.assertEqual((row["booked_kg_today"], row["remaining_capacity_kg_today"]), (3.0, 7.0))
        self.assertGreaterEqual(row["open_donations"], 1)
        detail = ok(C().get("/api/ngos/800"))["data"]
        self.assertIn("capacity_by_pickup_date", detail)
        self.assertEqual(detail["remaining_capacity_kg_today"], 7.0)
        own = ok(C().get("/api/ngos/800", token=T["ngo800"]))["data"]
        self.assertEqual(own["ngo_id"], 800)
        self.assertError(C().get("/api/ngos/801", token=T["ngo800"]), 404)    # other NGO hidden
        for path in ("/api/ngos", "/api/ngos/map"):
            self.assertError(C().get(path, token=T["ngo800"]), 403)
            self.assertError(C().get(path, token=T["staff"]), 403)
        base.sql("UPDATE donation SET status = 'CANCELLED', cancelled_at = NOW() WHERE donation_id = 47901")


# ================================================================ donations
class TestD_Donations(Api):
    def recs(self, batch_id, token=None):
        kw = {} if token is None else {"token": token}
        return ok(C().get(f"/api/batches/{batch_id}/donation-recommendations", **kw))["data"]

    def test_01_eligible_and_ineligible_batches(self):
        base.make_batch(48001, 900, 4, expiry=3, risk=0.80)                    # eligible
        base.make_batch(48002, 900, 4, expiry=1, risk=0.90)                    # < 2 days to expiry
        base.make_batch(48003, 900, 4, expiry=5, risk=0.50)                    # risk below 0.70
        base.make_batch(48004, 900, 4, expiry=5, risk=0.90)                    # fully reserved
        base.sql("UPDATE inventory_batch SET qty_reserved = qty_remaining WHERE batch_id = 48004")
        base.make_batch(48005, 901, 4, expiry=5, risk=0.90)                    # no unit weight
        ok(C().post("/api/donations/match"))
        r = self.recs(48001)
        self.assertTrue(r["matched"])
        rec = r["recommendations"][0]
        self.assertEqual((rec["qty"], rec["offer_unit_price"]), (4, 5.0))   # 50% of original_price 10.00
        self.assertEqual(r["decided_by"], "sp_match_donations (database business rules)")
        for bid in (48002, 48003, 48004, 48005):
            body = ok(C().get(f"/api/batches/{bid}/donation-recommendations"))
            self.assertFalse(body["data"]["matched"], bid)
            self.assertIn("sp_match_donations", body["message"])
        self.assertError(C().get("/api/batches/999999/donation-recommendations"), 404)

    def test_02_category_and_capacity_matching(self):
        base.make_batch(48011, 900, 30, expiry=6, risk=0.85)                    # Dairy, 30 x 1 kg
        base.make_batch(48012, 903, 3, expiry=6, risk=0.85)                     # Bakery
        ok(C().post("/api/donations/match"))
        dairy = self.recs(48011)["recommendations"][0]
        cap = base.sql("SELECT capacity_kg_per_day FROM ngo WHERE ngo_id=%s", dairy["ngo_id"])[0][0]
        self.assertLessEqual(dairy["qty"], float(cap))                         # capacity-limited quantity
        self.assertEqual(dairy["qty"], 10)                                     # largest-capacity Dairy NGO (800: 10 kg)
        bakery = self.recs(48012)["recommendations"][0]
        accepts = bakery["ngo"]["accepts_categories"]
        self.assertTrue(accepts is None or "Bakery" in accepts)
        self.assertNotEqual(bakery["ngo_id"], 801)                            # Dairy-only NGO never offered Bakery
        self.assertEqual(bakery["ngo_id"], 810)                               # verified, accepts Bakery, 20 kg

    def test_03_approval_accept_pickup_and_isolation(self):
        base.make_batch(48021, 900, 4, expiry=3, risk=0.80)
        ok(C().post("/api/donations/match"))
        rec = self.recs(48021)["recommendations"][0]
        did = rec["donation_id"]
        self.assertError(C().post(f"/api/donations/{did}/approve", json={"approved_by": "x"}), 400, "cannot be supplied")
        self.assertError(C().post(f"/api/donations/{did}/approve", token=T["staff"]), 403)
        self.assertError(C().post(f"/api/donations/{did}/approve", token=T[f"ngo{rec['ngo_id']}"]), 403)
        approved = ok(C().post(f"/api/donations/{did}/approve"))["data"]
        self.assertEqual((approved["status"], approved["approved_by"]), ("OFFERED", base.EMAILS["manager"]))
        self.assertEqual(base.batch_state(48021)[1], 4)          # reserved on approval
        other = "ngo801" if rec["ngo_id"] == 800 else "ngo800"
        self.assertError(C().post(f"/api/donations/{did}/accept", token=T[other]), 404)   # other NGO: invisible
        self.assertError(C().get(f"/api/donations/{did}", token=T[other]), 404)
        mine = T[f"ngo{rec['ngo_id']}"]
        self.assertEqual(ok(C().post(f"/api/donations/{did}/accept", token=mine))["data"]["status"], "ACCEPTED")
        self.assertError(C().post(f"/api/donations/{did}/pickup", json={"picked_up_qty": 4}, token=mine), 403)
        done = ok(C().post(f"/api/donations/{did}/pickup", json={"picked_up_qty": 4}))["data"]
        self.assertEqual(done["status"], "PICKED_UP")
        self.assertEqual(base.batch_state(48021)[:2], (0, 0))
        events = [e["event"] for e in ok(C().get(f"/api/donations/{did}", token=mine))["data"]["timeline"]]
        self.assertEqual(events, ["MATCHED", "APPROVED_OFFERED", "ACCEPTED", "PICKED_UP"])

    def test_04_reject_and_cancel_release_reservations(self):
        base.make_batch(48031, 900, 4, expiry=3, risk=0.80)
        ok(C().post("/api/donations/match"))
        rec = self.recs(48031)["recommendations"][0]
        ok(C().post(f"/api/donations/{rec['donation_id']}/approve"))
        self.assertEqual(base.batch_state(48031)[1], 4)
        rejected = ok(C().post(f"/api/donations/{rec['donation_id']}/reject", json={"reason": "no transport"},
                               token=T[f"ngo{rec['ngo_id']}"]))["data"]
        self.assertEqual((rejected["status"], rejected["rejection_reason"]), ("REJECTED", "no transport"))
        self.assertEqual(base.batch_state(48031)[1], 0)           # released
        base.make_batch(48032, 900, 4, expiry=3, risk=0.80)
        ok(C().post("/api/donations/match"))
        rec2 = self.recs(48032)["recommendations"][0]
        ok(C().post(f"/api/donations/{rec2['donation_id']}/approve"))
        self.assertError(C().post(f"/api/donations/{rec2['donation_id']}/cancel", token=T[f"ngo{rec2['ngo_id']}"]), 403)
        self.assertEqual(ok(C().post(f"/api/donations/{rec2['donation_id']}/cancel"))["data"]["status"], "CANCELLED")
        self.assertEqual(base.batch_state(48032)[1], 0)

    def test_05_unauthorized_access(self):
        base.make_batch(48041, 900, 2, expiry=3, risk=0.80)
        for token, status in ((None, 401), (T["staff"], 403), (T["ngo800"], 403)):
            self.assertError(C().get("/api/batches/48041/donation-recommendations", token=token), status)
            self.assertError(C().post("/api/donations/match", token=token), status)
        self.assertError(C().get("/api/donations?ngo_id=801", token=T["ngo800"]), 403)


def main():
    global NAME
    args = sys.argv[1:]
    if not args or not args[0].startswith("restocker_test_"):
        sys.exit("usage: test_phase4f.py restocker_test_<new name> [unittest args]")
    NAME, rest = args[0], args[1:]
    try:
        base.setup_database(NAME)
        base.build_app(NAME)
        setup_ml_copies()
        setup_fixtures()
    except base.harness.SafetyStop as stop:
        print("STOP:", stop)
        sys.exit(2)
    try:
        result = unittest.main(module=__name__, argv=[sys.argv[0], "-v"] + rest, exit=False).result
    finally:
        base.SCRATCH.conn.close()
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
