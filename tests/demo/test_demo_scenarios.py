"""Current-date demo scenarios, exercised through the API in the DEMO PROFILE on a fresh clone.

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --mysql-database restocker_test_demo_<x> --auth-db restocker_test_demo_<x>_auth
    backend/.venv/Scripts/python.exe -I tests/demo/test_demo_scenarios.py

Seeds the scenarios (twice: idempotency), then drives every rule through the existing
endpoints and procedures. restocker_demo itself must stay unchanged.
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
import seed_demo_scenarios as seeder  # noqa: E402

DB = os.environ.get("DEMO_MYSQL_DATABASE", "")
if os.environ.get("RESTOCKER_PROFILE") != "demo" or not DB.startswith("restocker_test_demo_"):
    sys.exit("run in the demo profile against a restocker_test_demo_* clone")

import app as app_module  # noqa: E402

CLIENT = app_module.app.test_client()
EMAILS = {"manager": "manager@restocker.demo", "staff": "staff@restocker.demo", "ngo": "ngo@restocker.demo"}
PW = {"manager": "DEMO_MANAGER_PASSWORD", "staff": "DEMO_STAFF_PASSWORD", "ngo": "DEMO_NGO_PASSWORD"}
CONN = build_demo_db.connect()
CUR = CONN.cursor()
S = {}


def sql(query, *args):
    CUR.execute(f"USE `{DB}`")
    CUR.execute(query, args or None)
    return CUR.fetchall() if CUR.description else CUR.rowcount


class User:
    def __init__(self, key):
        r = CLIENT.post("/api/auth/login", json={"email": EMAILS[key], "password": os.environ[PW[key]]})
        assert r.status_code == 200, r.get_data(as_text=True)
        self.token = r.get_json()["data"]["access_token"]

    def call(self, method, path, json=None):
        return getattr(CLIENT, method)(path, json=json, headers={"Authorization": f"Bearer {self.token}"})

    def ok(self, method, path, json=None, status=200):
        r = self.call(method, path, json)
        assert r.status_code == status, (path, r.status_code, r.get_data(as_text=True))
        return r.get_json()


def setUpModule():
    S["demo_before"] = {t: build_demo_db.content_hash(CUR, "restocker_demo", t)
                        for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    S["hist_before"] = sql("SELECT COUNT(*), MAX(batch_id) FROM inventory_batch")[0]
    S["hist_hash"] = build_demo_db.content_hash(CUR, DB, "sale")
    S["created"], _ = seeder.seed(DB, log=lambda *a: None)
    S["second"] = seeder.seed(DB, log=lambda *a: None)
    S["ids"] = dict(sql("SELECT scenario_key, batch_id FROM demo_scenario_batch"))


def tearDownModule():
    after = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    assert after == S["demo_before"], "restocker_demo changed!"
    print("\nrestocker_demo MySQL content unchanged: True")


class A_Seeding(unittest.TestCase):
    def test_idempotent_insert_only(self):
        self.assertEqual(len(S["created"]), len(seeder.SCENARIOS))
        self.assertEqual((len(S["second"][0]), len(S["second"][1])), (0, len(seeder.SCENARIOS)))   # rerun: nothing new
        count, max_id = sql("SELECT COUNT(*), MAX(batch_id) FROM inventory_batch")[0]
        self.assertEqual(count, S["hist_before"][0] + len(seeder.SCENARIOS))
        self.assertTrue(all(b > S["hist_before"][1] for b in S["ids"].values()))          # new rows only
        self.assertEqual(build_demo_db.content_hash(CUR, DB, "sale"), S["hist_hash"])
        today = date.today()
        rows = {r[0]: r[1:] for r in sql("""SELECT b.batch_id, b.received_date, b.expiry_date, b.status, b.qty_reserved,
                                                   b.current_price = b.original_price AND b.original_price = p.base_price
                                            FROM inventory_batch b JOIN product p USING (product_id)
                                            WHERE b.batch_id IN (SELECT batch_id FROM demo_scenario_batch)""")}
        for key, pid, qty, rec, exp, risk, _d in seeder.SCENARIOS:
            r = rows[S["ids"][key]]
            self.assertEqual((r[0], r[1], r[2], r[3], r[4]),
                             (today + timedelta(days=rec), today + timedelta(days=exp), "ACTIVE", 0, 1), key)


class B_Inventory(unittest.TestCase):
    def test_expiring_low_stock_and_healthy(self):
        mgr = User("manager")
        soon = {r["batch_id"]: r for r in mgr.ok("get", "/api/reports/expiring-soon")["data"]}
        for key, exp in (("expiring_1d_markdown", 1), ("expiring_2d_markdown", 2), ("expiring_7d", 6), ("low_stock", 6),
                         ("donation_accept", 4)):
            self.assertEqual(soon[S["ids"][key]]["days_to_expiry"], exp, key)
        self.assertNotIn(S["ids"]["healthy_stock"], soon)
        within2 = {r["batch_id"] for r in mgr.ok("get", "/api/batches?expiring_within_days=2")["data"]}
        self.assertEqual(within2 & set(S["ids"].values()), {S["ids"]["expiring_1d_markdown"], S["ids"]["expiring_2d_markdown"]})
        low = {r["product_id"]: r for r in mgr.ok("get", "/api/reports/low-stock")["data"]}
        self.assertEqual((low[4]["total_available_stock"], low[4]["reorder_level"]), (5, 12))
        healthy = mgr.ok("get", f"/api/batches/{S['ids']['healthy_stock']}")["data"]
        self.assertEqual((healthy["qty_available"], healthy["status"]), (40, "ACTIVE"))
        self.assertIn(S["ids"]["healthy_stock"], {p["batch_id"] for p in mgr.ok("get", "/api/prices?product_id=19")["data"]})
        self.assertEqual(User("staff").call("get", "/api/reports/expiring-soon").status_code, 200)


class C_Markdowns(unittest.TestCase):
    def test_markdown_tiers_on_scenarios(self):
        mgr = User("manager")
        self.assertEqual(mgr.ok("get", "/api/prices?discounted=true")["count"], 0)     # nothing discounted before the run
        mgr.ok("post", "/api/markdowns/run")
        prices = {p["batch_id"]: p for p in mgr.ok("get", "/api/prices")["data"]}
        one, two = prices[S["ids"]["expiring_1d_markdown"]], prices[S["ids"]["expiring_2d_markdown"]]
        self.assertEqual(one["current_price"], round(one["original_price"] * 0.50, 2))
        self.assertEqual(two["current_price"], round(two["original_price"] * 0.65, 2))
        for key in ("expiring_7d", "healthy_stock", "low_stock", "donation_accept", "donation_reject"):
            p = prices[S["ids"][key]]
            self.assertEqual(p["current_price"], p["original_price"], key)              # rules not met: unchanged
        discounted = {p["batch_id"] for p in mgr.ok("get", "/api/prices?discounted=true")["data"]}
        self.assertEqual(discounted, {S["ids"]["expiring_1d_markdown"], S["ids"]["expiring_2d_markdown"]})
        self.assertEqual(mgr.ok("get", f"/api/batches/{S['ids']['expiring_2d_markdown']}/price-history")["count"], 1)
        self.assertEqual(User("staff").call("post", "/api/markdowns/run").status_code, 403)


class D_Donations(unittest.TestCase):
    def test_match_approve_accept_reject_pickup(self):
        mgr, ngo = User("manager"), User("ngo")
        self.assertEqual(ngo.ok("get", "/api/auth/me")["data"]["ngo_id"], 6)
        before = {b: mgr.ok("get", f"/api/batches/{b}/donation-recommendations")["data"]["matched"] for b in S["ids"].values()}
        self.assertFalse(any(before.values()))                                         # nothing until the procedure runs
        created = mgr.ok("post", "/api/donations/match")["data"]["donations_created"]
        recs = {}
        for key, bid in S["ids"].items():
            data = mgr.ok("get", f"/api/batches/{bid}/donation-recommendations")["data"]
            recs[key] = data["recommendations"]
        self.assertEqual({k for k, v in recs.items() if v}, {"donation_accept", "donation_reject"})   # rules decide
        self.assertGreaterEqual(created, 2)
        acc, rej = recs["donation_accept"][0], recs["donation_reject"][0]
        stored = {r[0]: r[1:] for r in sql("SELECT ngo_id, lat, lng FROM ngo")}
        for rec in (acc, rej):
            self.assertEqual(rec["ngo_id"], 6)                                         # Bakery -> NGO 6 (accepts all)
            self.assertEqual((rec["ngo"]["lat"], rec["ngo"]["lng"]), tuple(float(x) for x in stored[6]))
            orig = sql("SELECT original_price FROM inventory_batch b JOIN donation d USING (batch_id) WHERE d.donation_id=%s",
                       rec["donation_id"])[0][0]
            self.assertEqual(rec["offer_unit_price"], float(round(orig / 2, 2)))       # 50% of original price
        for rec in (acc, rej):
            mgr.ok("post", f"/api/donations/{rec['donation_id']}/approve")
        offered = {d["donation_id"] for d in ngo.ok("get", "/api/donations?status=OFFERED")["data"]}
        self.assertTrue({acc["donation_id"], rej["donation_id"]} <= offered)
        b_acc, b_rej = S["ids"]["donation_accept"], S["ids"]["donation_reject"]
        self.assertEqual([sql("SELECT qty_reserved FROM inventory_batch WHERE batch_id=%s", b)[0][0] for b in (b_acc, b_rej)],
                         [acc["qty"], rej["qty"]])
        sale = mgr.call("post", "/api/sales", json={"product_id": 7, "quantity": 21 - acc["qty"] + 1, "channel": "IN_STORE"})
        self.assertEqual(sale.status_code, 409)                                         # reserved stock is not sellable
        ngo.ok("post", f"/api/donations/{acc['donation_id']}/accept")
        ngo.ok("post", f"/api/donations/{rej['donation_id']}/reject", json={"reason": "no storage space"})
        self.assertEqual(sql("SELECT qty_reserved FROM inventory_batch WHERE batch_id=%s", b_rej)[0][0], 0)   # released
        self.assertEqual(ngo.call("post", f"/api/donations/{acc['donation_id']}/pickup", json={"picked_up_qty": acc["qty"]}).status_code, 403)
        mgr.ok("post", f"/api/donations/{acc['donation_id']}/pickup", json={"picked_up_qty": acc["qty"]})
        self.assertEqual(sql("SELECT qty_remaining, qty_reserved FROM inventory_batch WHERE batch_id=%s", b_acc)[0],
                         (20 - acc["qty"], 0))                                          # deducted
        tl = [e["event"] for e in ngo.ok("get", f"/api/donations/{acc['donation_id']}")["data"]["timeline"]]
        self.assertEqual(tl, ["MATCHED", "APPROVED_OFFERED", "ACCEPTED", "PICKED_UP"])
        rep = {r["status"]: r for r in mgr.ok("get", "/api/reports/donations")["data"]["by_status"]}
        self.assertEqual(rep["PICKED_UP"]["donations"], sql("SELECT COUNT(*) FROM donation WHERE status='PICKED_UP'")[0][0])


class E_Auth(unittest.TestCase):
    def test_logins_logout_and_roles(self):
        for key, role in (("manager", "MANAGER"), ("staff", "STAFF"), ("ngo", "NGO")):
            u = User(key)
            self.assertEqual(u.ok("get", "/api/auth/me")["data"]["role"], role)
            u.ok("post", "/api/auth/logout")
            self.assertEqual(u.call("get", "/api/auth/me").status_code, 401)            # session revoked
        staff, ngo = User("staff"), User("ngo")
        self.assertEqual(staff.call("post", "/api/donations/match").status_code, 403)
        self.assertEqual(staff.call("get", "/api/users").status_code, 403)
        self.assertEqual(ngo.call("get", "/api/batches").status_code, 403)
        self.assertEqual(ngo.call("get", "/api/forecasts/demand").status_code, 403)
        self.assertEqual(CLIENT.get("/api/batches").status_code, 401)
        self.assertEqual(CLIENT.post("/api/auth/login", json={"email": EMAILS["manager"], "password": "not-the-password"}).status_code, 401)
        h = CLIENT.get("/api/health").get_json()["data"]
        self.assertEqual(h["profile"], "demo")


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0], "-v"], exit=False).result
    CONN.close()
    sys.exit(0 if result.wasSuccessful() else 1)
