"""Phase 5.4 NGO donation lifecycle, visibility and isolation — through the API in the DEMO PROFILE
on a fresh clone with the current-date scenarios seeded.

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --mysql-database restocker_test_demo_<x> --auth-db restocker_test_demo_<x>_auth
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_ngo_lifecycle.py

A second NGO account (another NGO, random password, never printed) is created in the clone's
own auth database for the cross-NGO checks. restocker_demo must stay unchanged.
"""
import os
import secrets
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "demo"))

import build_demo_db  # noqa: E402

DB = os.environ.get("DEMO_MYSQL_DATABASE", "")
AUTH_DB = os.environ.get("DEMO_MONGO_AUTH_DB_NAME", "")
if os.environ.get("RESTOCKER_PROFILE") != "demo" or not DB.startswith("restocker_test_demo_") or not AUTH_DB.startswith("restocker_test_demo_"):
    sys.exit("run in the demo profile against a restocker_test_demo_* clone")

import app as app_module  # noqa: E402
import auth  # noqa: E402
import extensions  # noqa: E402

CLIENT = app_module.app.test_client()
CONN = build_demo_db.connect()
CUR = CONN.cursor()
S = {}
OTHER_EMAIL = "ngo-other@restocker.test"
OTHER_PW = secrets.token_urlsafe(24)


def sql(query, *args):
    CUR.execute(f"USE `{DB}`")
    CUR.execute(query, args or None)
    return CUR.fetchall() if CUR.description else CUR.rowcount


class User:
    def __init__(self, email, password):
        r = CLIENT.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.get_data(as_text=True)
        self.token = r.get_json()["data"]["access_token"]

    def call(self, method, path, json=None):
        return getattr(CLIENT, method)(path, json=json, headers={"Authorization": f"Bearer {self.token}"})

    def ok(self, method, path, json=None, status=200):
        r = self.call(method, path, json)
        assert r.status_code == status, (path, r.status_code, r.get_data(as_text=True))
        return r.get_json()

    def status(self, method, path, json=None):
        r = self.call(method, path, json)
        return r.status_code, (r.get_json() or {}).get("error", {}).get("message", "")


def batch(batch_id):
    return sql("SELECT qty_remaining, qty_reserved, status FROM inventory_batch WHERE batch_id=%s", batch_id)[0]


def setUpModule():
    S["demo_before"] = {t: build_demo_db.content_hash(CUR, "restocker_demo", t)
                        for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    with app_module.app.app_context():
        S["other_ngo"] = sql("SELECT ngo_id FROM ngo WHERE ngo_id <> 6 AND is_verified = 1 ORDER BY ngo_id LIMIT 1")[0][0]
        db = extensions.mongo_client[AUTH_DB]
        if db.users.find_one({"email": OTHER_EMAIL}) is None:
            auth.create_user(db, OTHER_EMAIL, OTHER_PW, auth.NGO, name="Other NGO (test)", ngo_id=S["other_ngo"])
        else:
            raise SystemExit("second NGO test account already exists: use a fresh clone")
    S["manager"] = User("manager@restocker.demo", os.environ["DEMO_MANAGER_PASSWORD"])
    S["staff"] = User("staff@restocker.demo", os.environ["DEMO_STAFF_PASSWORD"])
    S["ngo"] = User("ngo@restocker.demo", os.environ["DEMO_NGO_PASSWORD"])
    S["other"] = User(OTHER_EMAIL, OTHER_PW)
    ids = dict(sql("SELECT scenario_key, batch_id FROM demo_scenario_batch"))
    S["rusk"], S["buns"] = ids["donation_accept"], ids["donation_reject"]


def tearDownModule():
    after = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    assert after == S["demo_before"], "restocker_demo changed!"
    print("\nrestocker_demo MySQL content unchanged: True")


def pending_for(batch_id):
    rows = S["manager"].ok("get", f"/api/donations?status=PENDING_APPROVAL&batch_id={batch_id}")["data"]
    assert len(rows) == 1, rows
    return rows[0]


class A_Lifecycle(unittest.TestCase):
    def test_1_full_lifecycle_visibility_and_inventory(self):
        mg, ngo, other = S["manager"], S["ngo"], S["other"]
        mg.ok("post", "/api/donations/match")
        rusk, buns = pending_for(S["rusk"]), pending_for(S["buns"])
        self.assertEqual({rusk["ngo_id"], buns["ngo_id"]}, {6})

        # Pending recommendations are invisible to the NGO (list and detail) until the manager approves.
        listed = {d["donation_id"] for d in ngo.ok("get", "/api/donations")["data"]}
        self.assertNotIn(rusk["donation_id"], listed)
        self.assertEqual(ngo.status("get", f"/api/donations/{rusk['donation_id']}")[0], 404)
        self.assertEqual(ngo.status("post", f"/api/donations/{rusk['donation_id']}/accept")[0], 404)

        for d in (rusk, buns):
            mg.ok("post", f"/api/donations/{d['donation_id']}/approve")
        self.assertEqual(batch(S["rusk"])[1], rusk["qty"])                 # approval reserved the stock

        # NGO 6 sees exactly its own offers, with the read-only batch facts.
        mine = ngo.ok("get", "/api/donations")["data"]
        self.assertTrue(mine and all(d["ngo_id"] == 6 and d["offered_at"] for d in mine))
        offer = ngo.ok("get", f"/api/donations/{rusk['donation_id']}")["data"]
        expiry, orig, days = sql("SELECT b.expiry_date, b.original_price, DATEDIFF(d.pickup_by, CURDATE()) FROM donation d "
                                 "JOIN inventory_batch b ON b.batch_id=d.batch_id WHERE d.donation_id=%s", rusk["donation_id"])[0]
        self.assertEqual((offer["status"], offer["category_name"], offer["expiry_date"], offer["original_price"], offer["days_to_pickup_deadline"]),
                         ("OFFERED", "Bakery", expiry.isoformat(), float(orig), days))
        self.assertTrue(offer["timeline"])

        # Another NGO cannot see or act on NGO 6's offers, whatever ids it sends.
        self.assertFalse([d for d in other.ok("get", "/api/donations")["data"] if d["ngo_id"] != S["other_ngo"]])
        self.assertEqual(other.status("get", "/api/donations?ngo_id=6")[0], 403)
        for method, path in (("get", ""), ("post", "/accept"), ("post", "/reject")):
            self.assertEqual(other.status(method, f"/api/donations/{rusk['donation_id']}{path}")[0], 404)
        self.assertEqual(other.status("get", "/api/ngos/6")[0], 404)
        self.assertEqual(sql("SELECT status FROM donation WHERE donation_id=%s", rusk["donation_id"])[0][0], "OFFERED")

        # ACCEPT: no inventory change at all.
        before = batch(S["rusk"])
        r = ngo.ok("post", f"/api/donations/{rusk['donation_id']}/accept")
        self.assertEqual(r["data"]["status"], "ACCEPTED")
        self.assertEqual(batch(S["rusk"]), before)
        self.assertEqual(ngo.status("post", f"/api/donations/{rusk['donation_id']}/accept")[0], 409)
        self.assertEqual(ngo.status("post", f"/api/donations/{rusk['donation_id']}/reject")[0], 409)

        # REJECT: releases the reservation, stock stays on the shelf.
        before = batch(S["buns"])
        r = ngo.ok("post", f"/api/donations/{buns['donation_id']}/reject", {"reason": "No cold storage this week"})
        self.assertEqual((r["data"]["status"], r["data"]["rejection_reason"]), ("REJECTED", "No cold storage this week"))
        self.assertEqual(batch(S["buns"]), (before[0], before[1] - buns["qty"], before[2]))
        self.assertEqual(ngo.status("post", f"/api/donations/{buns['donation_id']}/accept")[0], 409)

        # NGO cannot use manager operations.
        for path in (f"/api/donations/{rusk['donation_id']}/pickup", f"/api/donations/{rusk['donation_id']}/approve",
                     f"/api/donations/{rusk['donation_id']}/cancel", "/api/donations/match", "/api/donations/expire"):
            self.assertEqual(ngo.status("post", path, {"picked_up_qty": rusk["qty"]})[0], 403, path)

        # PICKUP (manager only) is the only step that deducts stock.
        before = batch(S["rusk"])
        mg.ok("post", f"/api/donations/{rusk['donation_id']}/pickup", {"picked_up_qty": rusk["qty"]})
        after = batch(S["rusk"])
        self.assertEqual((after[0], after[1]), (before[0] - rusk["qty"], before[1] - rusk["qty"]))
        done = ngo.ok("get", f"/api/donations/{rusk['donation_id']}")["data"]
        self.assertEqual((done["status"], done["picked_up_qty"]), ("PICKED_UP", rusk["qty"]))
        S["picked"] = rusk["donation_id"]

    def test_2_deadline_passed_offer_is_not_acceptable_then_expires(self):
        mg, ngo = S["manager"], S["ngo"]
        mg.ok("post", "/api/donations/match")                                # buns eligible again after the rejection
        d = pending_for(S["buns"])
        mg.ok("post", f"/api/donations/{d['donation_id']}/approve")
        # Test fixture on the isolated clone: move the pickup deadline into the past.
        sql("UPDATE donation SET pickup_by = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE donation_id=%s", d["donation_id"])
        CONN.commit()
        offer = ngo.ok("get", f"/api/donations/{d['donation_id']}")["data"]
        self.assertEqual((offer["status"], offer["days_to_pickup_deadline"]), ("OFFERED", -1))
        code, msg = ngo.status("post", f"/api/donations/{d['donation_id']}/accept")
        self.assertEqual((code, msg), (409, "Donation pickup deadline has passed"))
        mg.ok("post", "/api/donations/expire")
        self.assertEqual(ngo.ok("get", f"/api/donations/{d['donation_id']}")["data"]["status"], "EXPIRED")
        self.assertEqual(batch(S["buns"])[1], 0)                              # reservation released by expiry
        self.assertEqual(ngo.status("post", f"/api/donations/{d['donation_id']}/reject")[0], 409)

    def test_3_roles_and_authentication(self):
        self.assertEqual(CLIENT.get("/api/donations").status_code, 401)
        self.assertEqual(S["staff"].status("get", "/api/donations")[0], 403)
        self.assertEqual(S["staff"].status("post", f"/api/donations/{S.get('picked', 1)}/accept")[0], 403)
        self.assertEqual(S["manager"].status("post", f"/api/donations/{S.get('picked', 1)}/accept")[0], 403)
        self.assertEqual(S["ngo"].status("get", "/api/reports/impact")[0], 403)
        self.assertEqual(S["ngo"].status("get", "/api/batches")[0], 403)
        self.assertEqual(S["ngo"].status("get", "/api/flags")[0], 403)
        self.assertEqual(S["ngo"].ok("get", "/api/ngos/6")["data"]["ngo_id"], 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
