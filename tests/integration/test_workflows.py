"""Cross-module workflow tests (Phase 4F integration readiness).

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I tests/integration/test_workflows.py restocker_test_<new_name>

Every sequence starts with a real login through the API and verifies results in the
database. Scratch databases only (each must be new; nothing is dropped):
  MySQL <name>, MongoDB <name>_auth, <name>_fc, <name>_risk (copies of the prediction DBs).
The real forecast, risk and ETL databases are only read.
"""
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "api"))
import test_api as base  # noqa: E402
import test_phase4f as p4  # noqa: E402

PASSWORD = base.PASSWORD


def raw():
    return base.client.raw


def login(key):
    resp = raw().post("/api/auth/login", json={"email": base.EMAILS[key], "password": PASSWORD})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]["access_token"]


class Session:
    """A logged-in user calling the API."""

    def __init__(self, key):
        self.token = login(key)

    def call(self, method, path, **kw):
        return getattr(raw(), method)(path, headers={"Authorization": f"Bearer {self.token}"}, **kw)

    def get(self, path, status=200):
        resp = self.call("get", path)
        assert resp.status_code == status, (path, resp.status_code, resp.get_data(as_text=True))
        return resp.get_json()

    def post(self, path, json=None, status=200):
        resp = self.call("post", path, json=json)
        assert resp.status_code == status, (path, resp.status_code, resp.get_data(as_text=True))
        return resp.get_json()


def day(offset):
    return (date.today() + timedelta(days=offset)).isoformat()


def db_batch(batch_id):
    return base.sql("SELECT qty_remaining, qty_reserved, status, current_price FROM inventory_batch WHERE batch_id=%s",
                    batch_id)[0]


def new_batch(mgr, product_id, qty, expiry, risk, price=None):
    body = {"product_id": product_id, "qty_received": qty, "expiry_date": day(expiry), "risk_score": risk}
    if price is not None:
        body["current_price"] = price
    return mgr.post("/api/batches", json=body, status=201)["data"]["batch_id"]


def recommendation(mgr, batch_id):
    recs = mgr.get(f"/api/batches/{batch_id}/donation-recommendations")["data"]["recommendations"]
    assert len(recs) == 1, recs
    return recs[0]


class TestW0_Authentication(unittest.TestCase):
    def test_login_roles_logout_expiry_and_invalid_credentials(self):
        for key, role in (("manager", "MANAGER"), ("staff", "STAFF"), ("ngo800", "NGO")):
            s = Session(key)
            me = s.get("/api/auth/me")["data"]
            self.assertEqual(me["role"], role)
            self.assertNotIn("password_hash", me)
        self.assertEqual(Session("ngo800").get("/api/auth/me")["data"]["ngo_id"], 800)
        bad = raw().post("/api/auth/login", json={"email": base.EMAILS["manager"], "password": "wrong-password-1"})
        self.assertEqual(bad.status_code, 401)
        self.assertNotIn("access_token", bad.get_data(as_text=True))
        s = Session("staff")
        s.post("/api/auth/logout")
        self.assertEqual(s.call("get", "/api/auth/me").status_code, 401)          # revoked
        e = Session("staff")
        import hashlib
        p4.mongo()[base.AUTH_DB_NAME].auth_sessions.update_one(
            {"token_hash": hashlib.sha256(e.token.encode()).hexdigest()},
            {"$set": {"expires_at": datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)}})
        self.assertEqual(e.call("get", "/api/auth/me").status_code, 401)          # expired
        self.assertEqual(Session("staff").call("post", "/api/donations/match").status_code, 403)
        self.assertEqual(Session("ngo800").call("get", "/api/batches").status_code, 403)


class TestW1_SaleFEFO(unittest.TestCase):
    def test_login_inventory_sale_fefo_report(self):
        mgr = Session("manager")
        base.make_product(960)
        self.assertEqual(mgr.get("/api/products/960")["data"]["name"], "TEST product 960")
        early = new_batch(mgr, 960, 3, expiry=2, risk=0.1, price=10)
        late = new_batch(mgr, 960, 10, expiry=5, risk=0.1, price=12)
        listing = {b["batch_id"]: b for b in mgr.get("/api/batches?product_id=960")["data"]}
        self.assertEqual((listing[early]["qty_available"], listing[late]["qty_available"]), (3, 10))
        sale = mgr.post("/api/sales", json={"product_id": 960, "quantity": 5, "channel": "IN_STORE"}, status=201)["data"]
        self.assertEqual([(ln["batch_id"], ln["qty"]) for ln in sale["lines"]], [(early, 3), (late, 2)])   # FEFO
        self.assertEqual(sale["total_amount"], 3 * 10 + 2 * 12)
        self.assertEqual(db_batch(early)[:3], (0, 0, "DEPLETED"))
        self.assertEqual(db_batch(late)[:2], (8, 0))
        base.sql("UPDATE inventory_batch SET qty_reserved = 8 WHERE batch_id = %s", late)   # all left is reserved
        before = base.sql("SELECT COUNT(*) FROM sale")[0][0]
        resp = mgr.call("post", "/api/sales", json={"product_id": 960, "quantity": 1, "channel": "ONLINE"})
        self.assertEqual(resp.status_code, 409)                                      # reserved stock never sold
        self.assertEqual((base.sql("SELECT COUNT(*) FROM sale")[0][0], db_batch(late)[:2]), (before, (8, 8)))
        base.sql("UPDATE inventory_batch SET qty_reserved = 0 WHERE batch_id = %s", late)
        resp = mgr.call("post", "/api/sales", json={"product_id": 960, "quantity": 999, "channel": "ONLINE"})
        self.assertEqual(resp.status_code, 409)                                      # insufficient: rolled back
        self.assertEqual(db_batch(late)[:2], (8, 0))
        self.assertEqual(base.sql("SELECT COUNT(*) FROM inventory_batch WHERE qty_remaining < 0")[0][0], 0)
        rep = {r["product_id"]: r for r in mgr.get("/api/reports/sales?group_by=product")["data"]}[960]
        units, revenue = base.sql("""SELECT SUM(s.qty), SUM(s.qty * s.unit_price) FROM sale s
                                     JOIN inventory_batch b USING (batch_id) WHERE b.product_id = 960""")[0]
        self.assertEqual((rep["units_sold"], rep["revenue"], rep["transactions"]), (int(units), float(revenue), 1))
        empty = mgr.get(f"/api/reports/sales?date_from={day(400)}")
        self.assertEqual((empty["count"], empty["summary"]["units_sold"]), (0, 0))   # empty period does not crash


class TestW2_DonationLifecycle(unittest.TestCase):
    def test_match_approve_accept_pickup_report(self):
        mgr = Session("manager")
        bid = new_batch(mgr, 900, 4, expiry=3, risk=0.8)
        self.assertEqual(mgr.get(f"/api/batches/{bid}")["data"]["qty_available"], 4)
        mgr.post("/api/donations/match")
        rec = recommendation(mgr, bid)
        self.assertEqual(rec["offer_unit_price"], 5.0)                               # 50% of original 10.00
        pending = {d["donation_id"] for d in mgr.get("/api/donations?status=PENDING_APPROVAL")["data"]}
        self.assertIn(rec["donation_id"], pending)
        mgr.post(f"/api/donations/{rec['donation_id']}/approve")
        b = mgr.get(f"/api/batches/{bid}")["data"]
        self.assertEqual((b["qty_reserved"], b["qty_available"]), (rec["qty"], 4 - rec["qty"]))
        ngo = Session(f"ngo{rec['ngo_id']}")
        mine = {d["donation_id"]: d for d in ngo.get("/api/donations")["data"]}
        self.assertEqual(mine[rec["donation_id"]]["status"], "OFFERED")
        ngo.post(f"/api/donations/{rec['donation_id']}/accept")
        mgr.post(f"/api/donations/{rec['donation_id']}/pickup", json={"picked_up_qty": rec["qty"]})
        b = mgr.get(f"/api/batches/{bid}")["data"]
        self.assertEqual((b["qty_remaining"], b["qty_reserved"]), (4 - rec["qty"], 0))
        detail = ngo.get(f"/api/donations/{rec['donation_id']}")["data"]
        self.assertEqual([e["event"] for e in detail["timeline"]], ["MATCHED", "APPROVED_OFFERED", "ACCEPTED", "PICKED_UP"])
        report = mgr.get("/api/reports/donations")["data"]
        by_status = {r["status"]: r for r in report["by_status"]}
        n, units = base.sql("SELECT COUNT(*), SUM(picked_up_qty) FROM donation WHERE status='PICKED_UP'")[0]
        self.assertEqual((by_status["PICKED_UP"]["donations"], by_status["PICKED_UP"]["units_picked_up"]), (n, int(units)))
        self.assertEqual(report["summary"]["donations"], base.sql("SELECT COUNT(*) FROM donation")[0][0])
        impact = mgr.get("/api/reports/impact")["data"]
        self.assertEqual(impact["total_units_donated"], int(units))

    def test_expiry_releases_reservation(self):
        mgr = Session("manager")
        bid = new_batch(mgr, 900, 2, expiry=5, risk=0.8)
        mgr.post("/api/donations/match")
        rec = recommendation(mgr, bid)
        mgr.post(f"/api/donations/{rec['donation_id']}/approve")
        self.assertEqual(db_batch(bid)[1], rec["qty"])
        base.sql("UPDATE donation SET pickup_by = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE donation_id = %s",
                 rec["donation_id"])                                                  # pickup window passed
        mgr.post("/api/donations/expire")
        self.assertEqual(mgr.get(f"/api/donations/{rec['donation_id']}")["data"]["status"], "EXPIRED")
        self.assertEqual(db_batch(bid)[1], 0)                                         # released


class TestW3_MapToApproval(unittest.TestCase):
    def test_map_category_detail_recommendation_approval(self):
        mgr = Session("manager")
        bakery_map = mgr.get("/api/ngos/map?category=Bakery&eligible=true")
        ids = {m["ngo_id"] for m in bakery_map["data"]}
        self.assertIn(810, ids)
        stored = base.sql("SELECT lat, lng FROM ngo WHERE ngo_id = 810")[0]
        marker = [m for m in bakery_map["data"] if m["ngo_id"] == 810][0]
        self.assertEqual((marker["lat"], marker["lng"]), (float(stored[0]), float(stored[1])))
        detail = mgr.get("/api/ngos/810")["data"]
        self.assertEqual((detail["accepts_categories"], detail["has_valid_coordinates"]), (["Bakery"], True))
        bid = new_batch(mgr, 903, 3, expiry=4, risk=0.85)
        mgr.post("/api/donations/match")
        rec = recommendation(mgr, bid)
        self.assertEqual(rec["ngo_id"], 810)
        self.assertIn(rec["ngo_id"], ids)                                             # recommended NGO is on the filtered map
        mgr.post(f"/api/donations/{rec['donation_id']}/approve")
        booked = {r["pickup_by"]: r for r in mgr.get("/api/ngos/810")["data"]["capacity_by_pickup_date"]}
        slot = booked[rec["pickup_by"]]
        self.assertEqual((slot["booked_kg"], slot["remaining_kg"]), (3.0, 17.0))       # kg = qty x 1 kg


class TestW4_Forecasts(unittest.TestCase):
    def test_forecast_product_filter_and_display_fields(self):
        mgr = Session("manager")
        body = mgr.get("/api/forecasts/demand?product_id=1")
        self.assertTrue(body["is_synthetic"])
        dates = [r["forecast_date"] for r in body["data"]]
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(len(body["data"]), 7)
        sys.path.insert(0, str(REPO / "etl"))
        from reader import open_dataset
        name = open_dataset(p4.mongo(), body["forecast_run"]["dataset"]["etl_db"])["products"].find_one({"_id": 1})["name"]
        self.assertEqual({r["product_name"] for r in body["data"]}, {name})
        self.assertEqual({r["model_id"] for r in body["data"]}, {"hgb_poisson"})


class TestW5_Risk(unittest.TestCase):
    def test_current_version_and_evaluation_separation(self):
        mgr = Session("manager")
        cur = mgr.get("/api/risk/batches")
        ev = mgr.get("/api/risk/batches?set=evaluation")
        self.assertEqual({r["model_version"] for r in cur["data"]}, {"hgb-unsold-risk-1.0.1"})
        self.assertEqual({r["prediction_set"] for r in ev["data"]}, {"out_of_time_evaluation"})
        self.assertTrue(cur["is_synthetic"] and ev["is_synthetic"])
        ops = base.sql("SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id")
        mgr.get("/api/risk/batches?predicted_unsold=true")
        self.assertEqual(base.sql("SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id"), ops)


class TestW6_Markdowns(unittest.TestCase):
    def test_markdown_skips_reserved_and_pending_stock(self):
        mgr = Session("manager")
        base.make_product(970)
        free = new_batch(mgr, 970, 5, expiry=1, risk=0.9, price=10)
        reserved = new_batch(mgr, 970, 5, expiry=1, risk=0.9, price=10)
        pending = new_batch(mgr, 970, 5, expiry=1, risk=0.9, price=10)
        base.sql("UPDATE inventory_batch SET qty_reserved = 2 WHERE batch_id = %s", reserved)
        base.make_pending(79001, pending, 2, ngo_id=800, pickup=1)
        mgr.post("/api/markdowns/run")
        prices = {p["batch_id"]: p for p in mgr.get("/api/prices?product_id=970")["data"]}
        self.assertEqual((prices[free]["current_price"], prices[free]["discount_percent"]), (5.0, 50.0))   # <=1 day, risk>=0.6
        self.assertEqual((prices[reserved]["current_price"], prices[pending]["current_price"]), (10.0, 10.0))
        changes = mgr.get(f"/api/price-changes?batch_id={free}")["data"]
        self.assertEqual([(c["old_price"], c["new_price"], c["discount_percent"]) for c in changes], [(10.0, 5.0, 50.0)])
        self.assertEqual(mgr.get(f"/api/price-changes?batch_id={reserved}")["count"], 0)
        mgr.post("/api/markdowns/run")                                                # idempotent, never compounds
        self.assertEqual(db_batch(free)[3], 5)
        self.assertEqual(mgr.get(f"/api/price-changes?batch_id={free}")["count"], 1)


class TestW7_NgoIsolation(unittest.TestCase):
    def test_ngo_sees_own_offers_accepts_rejects_and_is_denied_elsewhere(self):
        mgr = Session("manager")
        b1, b2 = new_batch(mgr, 900, 2, expiry=6, risk=0.8), new_batch(mgr, 900, 2, expiry=7, risk=0.8)
        mgr.post("/api/donations/match")
        r1, r2 = recommendation(mgr, b1), recommendation(mgr, b2)
        self.assertEqual((r1["ngo_id"], r2["ngo_id"]), (800, 800))
        base.make_batch(79101, 900, 2, expiry=9, risk=0.1)
        base.make_pending(79102, 79101, 1, ngo_id=800, pickup=9)                     # never offered
        ngo = Session("ngo800")
        self.assertNotIn(79102, {d["donation_id"] for d in ngo.get("/api/donations")["data"]})
        ngo.get("/api/donations/79102", status=404)
        for r in (r1, r2):
            mgr.post(f"/api/donations/{r['donation_id']}/approve")
        offered = {d["donation_id"] for d in ngo.get("/api/donations?status=OFFERED")["data"]}
        self.assertTrue({r1["donation_id"], r2["donation_id"]} <= offered)
        other = Session("ngo801")
        other.get(f"/api/donations/{r1['donation_id']}", status=404)
        self.assertEqual(other.call("post", f"/api/donations/{r1['donation_id']}/accept").status_code, 404)
        self.assertEqual(ngo.call("get", "/api/donations?ngo_id=801").status_code, 403)
        ngo.get("/api/ngos/801", status=404)
        self.assertEqual(ngo.post(f"/api/donations/{r1['donation_id']}/accept")["data"]["status"], "ACCEPTED")
        self.assertEqual(ngo.post(f"/api/donations/{r2['donation_id']}/reject", json={"reason": "full"})["data"]["status"],
                         "REJECTED")
        self.assertEqual((db_batch(b1)[1], db_batch(b2)[1]), (r1["qty"], 0))           # accepted keeps, rejected releases


class TestW8_Reports(unittest.TestCase):
    def test_reports_reconcile_and_handle_empty(self):
        mgr = Session("manager")
        inv = mgr.get("/api/reports/inventory-summary")["summary"]
        avail = base.sql("""SELECT SUM(qty_remaining - qty_reserved) FROM inventory_batch WHERE qty_remaining > 0
                            AND status IN ('ACTIVE','LOW_STOCK') AND (expiry_date IS NULL OR expiry_date >= CURDATE())""")[0][0]
        self.assertEqual(inv["units_available"], int(avail))
        self.assertEqual(inv["units_reserved"], int(base.sql("SELECT SUM(qty_reserved) FROM inventory_batch WHERE qty_remaining > 0")[0][0]))
        waste = mgr.get("/api/reports/waste")
        self.assertEqual(waste["summary"]["total_wasted_quantity"], sum(r["wasted_quantity"] for r in waste["data"]))
        for path in ("/api/reports/expiring-soon", "/api/reports/low-stock", "/api/reports/impact"):
            mgr.get(path)


class TestW9_Regressions(unittest.TestCase):
    def test_mongodb_outage_is_503_without_details(self):
        import extensions
        from pymongo import MongoClient
        mgr = Session("manager")
        real = extensions.mongo_client
        extensions.mongo_client = MongoClient("mongodb://127.0.0.1:1", serverSelectionTimeoutMS=200)   # nothing listens
        try:
            for path in ("/api/forecasts/demand", "/api/batches"):              # auth sessions live in MongoDB too
                resp = mgr.call("get", path)
                self.assertEqual(resp.status_code, 503, resp.get_data(as_text=True))
                body = resp.get_data(as_text=True)
                self.assertIn("Database is unavailable", body)
                self.assertNotIn("127.0.0.1", body)
        finally:
            extensions.mongo_client.close()
            extensions.mongo_client = real
        self.assertEqual(mgr.call("get", "/api/batches").status_code, 200)

    def test_forecast_date_parameters_match_other_endpoints(self):
        mgr = Session("manager")
        a = mgr.get("/api/forecasts/demand?product_id=2&date_from=2026-11-03&date_to=2026-11-04")["data"]
        b = mgr.get("/api/forecasts/demand?product_id=2&from=2026-11-03&to=2026-11-04")["data"]
        self.assertEqual([r["forecast_date"] for r in a], ["2026-11-03", "2026-11-04"])
        self.assertEqual(a, b)
        self.assertEqual(mgr.call("get", "/api/forecasts/demand?date_from=2026-11-05&date_to=2026-11-01").status_code, 400)


def main():
    args = sys.argv[1:]
    if not args or not args[0].startswith("restocker_test_"):
        sys.exit("usage: test_workflows.py restocker_test_<new name> [unittest args]")
    p4.NAME, rest = args[0], args[1:]
    try:
        base.setup_database(p4.NAME)
        base.build_app(p4.NAME)
        p4.setup_ml_copies()
        p4.setup_fixtures()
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
