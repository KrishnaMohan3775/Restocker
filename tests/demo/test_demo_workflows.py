"""State-changing demo workflows, run in the DEMO PROFILE against a fresh demo clone.

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    set RESTOCKER_PROFILE=demo, DEMO_MYSQL_DATABASE=restocker_test_demo_<x>,
        DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth and the three DEMO_*_PASSWORD variables
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --mysql-database restocker_test_demo_<x> \
        --auth-db restocker_test_demo_<x>_auth
    backend/.venv/Scripts/python.exe -I tests/demo/test_demo_workflows.py

The clone is built by the same builder as restocker_demo (identical content), so restocker_demo
itself stays pristine for the presentation. The test refuses to run against restocker_demo and
proves that restocker_demo's MySQL content is unchanged afterwards.
"""
import os
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "demo"))

import build_demo_db  # noqa: E402

DB = os.environ.get("DEMO_MYSQL_DATABASE", "")
if os.environ.get("RESTOCKER_PROFILE") != "demo" or not DB.startswith("restocker_test_demo_"):
    sys.exit("run in the demo profile against a restocker_test_demo_* clone (never restocker_demo)")

import app as app_module  # noqa: E402  (demo profile: startup guard checks DB and demo_provenance)
import auth  # noqa: E402

FLASK = app_module.app
CLIENT = FLASK.test_client()
EMAILS = {"manager": "manager@restocker.demo", "staff": "staff@restocker.demo", "ngo": "ngo@restocker.demo"}
PW = {"manager": "DEMO_MANAGER_PASSWORD", "staff": "DEMO_STAFF_PASSWORD", "ngo": "DEMO_NGO_PASSWORD"}
CONN = build_demo_db.connect()
CUR = CONN.cursor()
STATE = {}


def sql(query, *args):
    CUR.execute(f"USE `{DB}`")
    CUR.execute(query, args or None)
    return CUR.fetchall() if CUR.description else CUR.rowcount


def day(n):
    return (date.today() + timedelta(days=n)).isoformat()


def login(email, password):
    r = CLIENT.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, (email, r.get_data(as_text=True))
    return r.get_json()["data"]["access_token"]


class User:
    def __init__(self, key=None, email=None, password=None):
        self.token = login(email or EMAILS[key], password or os.environ[PW[key]])

    def call(self, method, path, json=None):
        return getattr(CLIENT, method)(path, json=json, headers={"Authorization": f"Bearer {self.token}"})

    def ok(self, method, path, json=None, status=200):
        r = self.call(method, path, json)
        assert r.status_code == status, (path, r.status_code, r.get_data(as_text=True))
        return r.get_json()


def ngo_user(ngo_id):
    """The demo NGO account if it owns ngo_id, else a scratch NGO account (clone auth DB only)."""
    if ngo_id == STATE["demo_ngo_id"]:
        return User("ngo")
    email, password = f"ngo{ngo_id}@test.demo", "Test-Ngo-Password-1"
    db = FLASK.extensions_mongo[FLASK.config["MONGO_AUTH_DB_NAME"]]
    if db.users.find_one({"email": email}) is None:
        auth.create_user(db, email, password, auth.NGO, ngo_id=ngo_id, created_by="test_demo_workflows")
    return User(email=email, password=password)


def batch(b):
    return sql("SELECT qty_remaining, qty_reserved, status, current_price FROM inventory_batch WHERE batch_id=%s", b)[0]


def receive(mgr, product_id, qty, expiry, risk, price=None):
    body = {"product_id": product_id, "qty_received": qty, "expiry_date": day(expiry), "risk_score": risk}
    if price is not None:
        body["current_price"] = price
    return mgr.ok("post", "/api/batches", json=body, status=201)["data"]["batch_id"]


def setUpModule():
    import extensions
    FLASK.extensions_mongo = extensions.mongo_client
    STATE["demo_before"] = {t: build_demo_db.content_hash(CUR, "restocker_demo", t)
                            for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    me = User("ngo").ok("get", "/api/auth/me")["data"]
    STATE["demo_ngo_id"] = me["ngo_id"]


def tearDownModule():
    after = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    assert after == STATE["demo_before"], "restocker_demo changed!"
    print("\nrestocker_demo MySQL content unchanged: True")


class T1_Profile(unittest.TestCase):
    def test_profile_and_logins(self):
        h = User("manager").ok("get", "/api/health")["data"]
        self.assertEqual((h["mysql"], h["profile"]), ("ok", "demo"))
        self.assertEqual(sql("SELECT DATABASE()")[0][0], DB)
        for key, role in (("manager", "MANAGER"), ("staff", "STAFF"), ("ngo", "NGO")):
            self.assertEqual(User(key).ok("get", "/api/auth/me")["data"]["role"], role)
        self.assertEqual(CLIENT.post("/api/auth/login", json={"email": EMAILS["staff"], "password": "wrong-pass-123"}).status_code, 401)
        self.assertIn(STATE["demo_ngo_id"], {r[0] for r in sql("SELECT ngo_id FROM ngo")})      # real NGO record


class T2_InventoryAndSales(unittest.TestCase):
    def test_inventory_sale_fefo_reserved_and_report(self):
        mgr = User("manager")
        listing = mgr.ok("get", "/api/batches?product_id=1")
        self.assertEqual(listing["count"], sql("SELECT COUNT(*) FROM inventory_batch WHERE product_id=1")[0][0])
        detail = mgr.ok("get", "/api/batches/1")["data"]
        self.assertEqual(detail["qty_available"], detail["qty_remaining"] - detail["qty_reserved"])
        early, late = receive(mgr, 1, 3, 2, 0.1, 30), receive(mgr, 1, 10, 5, 0.1, 30)
        sale = mgr.ok("post", "/api/sales", json={"product_id": 1, "quantity": 5, "channel": "IN_STORE"}, status=201)["data"]
        self.assertEqual([(ln["batch_id"], ln["qty"]) for ln in sale["lines"]], [(early, 3), (late, 2)])   # FEFO
        self.assertEqual(batch(early)[:3], (0, 0, "DEPLETED"))
        sql("UPDATE inventory_batch SET qty_reserved = qty_remaining WHERE batch_id = %s", late)       # reserve the rest
        self.assertEqual(mgr.call("post", "/api/sales", json={"product_id": 1, "quantity": 1, "channel": "ONLINE"}).status_code, 409)
        self.assertEqual(batch(late)[:2], (8, 8))
        sql("UPDATE inventory_batch SET qty_reserved = 0 WHERE batch_id = %s", late)
        rep = {r["product_id"]: r for r in mgr.ok("get", f"/api/reports/sales?group_by=product&date_from={day(0)}")["data"]}
        self.assertEqual(rep[1]["units_sold"], 5)
        hist = mgr.ok("get", "/api/reports/sales?group_by=product&date_to=2026-10-31")["summary"]
        self.assertEqual(hist["units_sold"], int(sql("SELECT SUM(qty) FROM sale WHERE sale_date < '2026-11-01'")[0][0]))


class T3_Markdowns(unittest.TestCase):
    def test_markdown_rules_on_received_stock(self):
        mgr = User("manager")
        free, held = receive(mgr, 2, 5, 1, 0.9, 20), receive(mgr, 2, 5, 1, 0.9, 20)
        sql("UPDATE inventory_batch SET qty_reserved = 2 WHERE batch_id = %s", held)
        mgr.ok("post", "/api/markdowns/run")
        prices = {p["batch_id"]: p for p in mgr.ok("get", "/api/prices?product_id=2")["data"]}
        self.assertEqual((prices[free]["current_price"], prices[held]["current_price"]), (10.0, 20.0))  # 50% / skipped
        self.assertEqual(mgr.ok("get", f"/api/price-changes?batch_id={free}")["count"], 1)
        before = sql("SELECT COUNT(*) FROM price_change")[0][0]
        mgr.ok("post", "/api/markdowns/run")
        self.assertEqual(sql("SELECT COUNT(*) FROM price_change")[0][0], before)                       # no compounding


class T4_Donations(unittest.TestCase):
    def test_match_approve_accept_pickup_and_reject(self):
        mgr = User("manager")
        accepted, rejected = receive(mgr, 1, 6, 3, 0.85), receive(mgr, 1, 4, 4, 0.85)
        mgr.ok("post", "/api/donations/match")
        recs = {}
        for b in (accepted, rejected):
            r = mgr.ok("get", f"/api/batches/{b}/donation-recommendations")["data"]
            self.assertTrue(r["matched"], b)
            recs[b] = r["recommendations"][0]
        orig = sql("SELECT original_price FROM inventory_batch WHERE batch_id=%s", accepted)[0][0]
        self.assertEqual(recs[accepted]["offer_unit_price"], float(round(orig / 2, 2)))             # 50% of original
        ngo_row = mgr.ok("get", f"/api/ngos/{recs[accepted]['ngo_id']}")["data"]
        self.assertTrue(ngo_row["is_verified"] and (ngo_row["accepts_categories"] is None or "Dairy" in ngo_row["accepts_categories"]))
        a, r_ = recs[accepted], recs[rejected]
        mgr.ok("post", f"/api/donations/{a['donation_id']}/approve")
        mgr.ok("post", f"/api/donations/{r_['donation_id']}/approve")
        self.assertEqual((batch(accepted)[1], batch(rejected)[1]), (a["qty"], r_["qty"]))            # reserved
        n1, n2 = ngo_user(a["ngo_id"]), ngo_user(r_["ngo_id"])
        n1.ok("post", f"/api/donations/{a['donation_id']}/accept")
        n2.ok("post", f"/api/donations/{r_['donation_id']}/reject", json={"reason": "demo test"})
        self.assertEqual(batch(rejected)[1], 0)                                                       # released
        mgr.ok("post", f"/api/donations/{a['donation_id']}/pickup", json={"picked_up_qty": a["qty"]})
        self.assertEqual(batch(accepted)[:2], (6 - a["qty"], 0))                                      # deducted
        timeline = [e["event"] for e in n1.ok("get", f"/api/donations/{a['donation_id']}")["data"]["timeline"]]
        self.assertEqual(timeline, ["MATCHED", "APPROVED_OFFERED", "ACCEPTED", "PICKED_UP"])
        STATE["matched_ngo"] = a["ngo_id"]

    def test_ngo_isolation_on_real_data(self):
        ngo = User("ngo")
        own = ngo.ok("get", "/api/donations")["data"]
        self.assertTrue(own and {d["ngo_id"] for d in own} == {STATE["demo_ngo_id"]})
        other = sql("SELECT donation_id, ngo_id FROM donation WHERE ngo_id <> %s AND offered_at IS NOT NULL LIMIT 1",
                    STATE["demo_ngo_id"])[0]
        self.assertEqual(ngo.call("get", f"/api/donations/{other[0]}").status_code, 404)
        self.assertEqual(ngo.call("get", f"/api/donations?ngo_id={other[1]}").status_code, 403)
        self.assertEqual(ngo.call("get", "/api/batches").status_code, 403)


class T5_PredictionsAndReports(unittest.TestCase):
    def test_forecasts_risk_and_reports(self):
        mgr = User("manager")
        fc = mgr.ok("get", "/api/forecasts/demand?product_id=1")
        names = dict(sql("SELECT product_id, name FROM product"))
        self.assertEqual({r["product_name"] for r in fc["data"]}, {names[1]})
        risk = mgr.ok("get", "/api/risk/batches")
        self.assertEqual({r["model_version"] for r in risk["data"]}, {"hgb-unsold-risk-1.0.1"})
        ops = dict(sql("SELECT batch_id, product_id FROM inventory_batch"))
        self.assertTrue(all(ops[r["batch_id"]] == r["product_id"] for r in risk["data"]))
        scores = sql("SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id")
        mgr.ok("get", "/api/risk/batches?set=evaluation")
        self.assertEqual(sql("SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id"), scores)   # never written
        for path in ("/api/reports/donations", "/api/reports/inventory-summary", "/api/reports/waste",
                     "/api/reports/impact", "/api/reports/low-stock"):
            mgr.ok("get", path)
        impact = mgr.ok("get", "/api/reports/impact")["data"]
        self.assertEqual(impact["total_units_donated"],
                         int(sql("SELECT COALESCE(SUM(picked_up_qty), 0) FROM donation WHERE status='PICKED_UP'")[0][0]))


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0], "-v"], exit=False).result
    CONN.close()
    sys.exit(0 if result.wasSuccessful() else 1)
