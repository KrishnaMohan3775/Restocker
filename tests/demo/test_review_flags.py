"""Phase 5.3 staff -> manager review flags, through the API in the DEMO PROFILE on a fresh clone.

Usage (repository root, backend virtualenv), on a clone with the current-date scenarios seeded:
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --mysql-database restocker_test_demo_<x> --auth-db restocker_test_demo_<x>_auth
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_review_flags.py

If the clone has no batch_review_flag table yet, the test first checks the 503 answer and then
applies the migration with demo/apply_review_flags.py (twice: idempotency).
"""
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "demo"))

import apply_review_flags  # noqa: E402
import build_demo_db  # noqa: E402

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

    def err(self, method, path, json=None):
        r = self.call(method, path, json)
        return r.status_code, (r.get_json() or {}).get("error", {}).get("message", "")


def setUpModule():
    S["demo_before"] = {t: build_demo_db.content_hash(CUR, "restocker_demo", t)
                        for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    S["staff"], S["manager"], S["ngo"] = User("staff"), User("manager"), User("ngo")
    present = sql("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='batch_review_flag'", DB)[0][0]
    S["missing_status"] = S["staff"].call("get", "/api/flags").status_code if not present else None
    S["apply"] = [apply_review_flags.apply(DB), apply_review_flags.apply(DB)]
    ids = dict(sql("SELECT scenario_key, batch_id FROM demo_scenario_batch"))
    assert {"expiring_1d_markdown", "donation_accept", "expiring_7d"} <= set(ids), "seed the scenarios first"
    S["ids"] = ids
    S["expired"] = sql("SELECT batch_id FROM inventory_batch WHERE status='EXPIRED' LIMIT 1")[0][0]
    S["depleted"] = sql("SELECT batch_id FROM inventory_batch WHERE status='DEPLETED' LIMIT 1")[0][0]


def tearDownModule():
    after = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    assert after == S["demo_before"], "restocker_demo changed!"
    print("\nrestocker_demo MySQL content unchanged: True")


class A_Installation(unittest.TestCase):
    def test_migration_idempotent_and_missing_table_is_503(self):
        if S["missing_status"] is not None:
            self.assertEqual(S["missing_status"], 503)
            self.assertEqual(S["apply"], ["created", "present"])
        else:
            self.assertEqual(S["apply"], ["present", "present"])

    def test_operational_database_refused(self):
        with self.assertRaises(build_demo_db.Stop):
            apply_review_flags.apply("restocker")


class B_Validation(unittest.TestCase):
    def test_invalid_requests(self):
        st, ids = S["staff"], S["ids"]
        b = ids["expiring_7d"]
        self.assertEqual(st.err("post", f"/api/batches/{b}/flags", {"reason": "BOGUS"})[0], 400)
        self.assertEqual(st.err("post", f"/api/batches/{b}/flags", {"reason": "OTHER"})[0], 400)
        self.assertEqual(st.err("post", f"/api/batches/{b}/flags", {"reason": "OTHER", "note": "   "})[0], 400)
        self.assertEqual(st.err("post", f"/api/batches/{b}/flags", {"reason": "HIGH_RISK", "flagged_by": "x"})[0], 400)
        self.assertEqual(st.err("post", f"/api/batches/{b}/flags", {"reason": "HIGH_RISK", "note": "x" * 256})[0], 400)
        self.assertEqual(st.err("post", "/api/batches/99999999/flags", {"reason": "HIGH_RISK"})[0], 404)
        status, msg = st.err("post", f"/api/batches/{S['expired']}/flags", {"reason": "NEAR_EXPIRY"})
        self.assertEqual(status, 409, msg)
        self.assertEqual(st.err("post", f"/api/batches/{S['depleted']}/flags", {"reason": "SLOW_MOVING"})[0], 409)
        self.assertEqual(sql("SELECT COUNT(*) FROM batch_review_flag WHERE batch_id IN (%s,%s,%s)", b, S["expired"], S["depleted"])[0][0], 0)

    def test_roles(self):
        b = S["ids"]["expiring_7d"]
        self.assertEqual(S["manager"].err("post", f"/api/batches/{b}/flags", {"reason": "HIGH_RISK"})[0], 403)
        self.assertEqual(S["ngo"].err("post", f"/api/batches/{b}/flags", {"reason": "HIGH_RISK"})[0], 403)
        self.assertEqual(S["ngo"].err("get", "/api/flags")[0], 403)
        self.assertEqual(S["staff"].err("post", "/api/flags/1/resolve")[0], 403)
        self.assertEqual(CLIENT.get("/api/flags").status_code, 401)


class C_Lifecycle(unittest.TestCase):
    def test_flag_persist_manager_sees_outcome_resolve_reflag(self):
        st, mg, ids = S["staff"], S["manager"], S["ids"]
        milk, rusk = ids["expiring_1d_markdown"], ids["donation_accept"]

        f1 = st.ok("post", f"/api/batches/{milk}/flags", {"reason": "NEAR_EXPIRY", "note": " Expires tomorrow, 18 left "}, 201)["data"]
        self.assertEqual((f1["status"], f1["flagged_by"], f1["note"]), ("OPEN", EMAILS["staff"], "Expires tomorrow, 18 left"))
        self.assertEqual((f1["price_changes_since_flag"], f1["latest_donation_status"]), (0, None))
        f2 = st.ok("post", f"/api/batches/{rusk}/flags", {"reason": "HIGH_RISK"}, 201)["data"]

        # persisted in MySQL, not only in the response
        row = sql("SELECT status, reason, flagged_by FROM batch_review_flag WHERE flag_id=%s", f1["flag_id"])[0]
        self.assertEqual(row, ("OPEN", "NEAR_EXPIRY", EMAILS["staff"]))

        # duplicate open flag: API 409, and the unique index refuses it at the database level too
        status, msg = st.err("post", f"/api/batches/{milk}/flags", {"reason": "SLOW_MOVING"})
        self.assertEqual(status, 409)
        self.assertIn(f"#{f1['flag_id']}", msg)
        with self.assertRaises(Exception) as dup:
            sql("INSERT INTO batch_review_flag (batch_id, reason, flagged_by) VALUES (%s, 'HIGH_RISK', 'x')", milk)
        self.assertIn("1062", str(dup.exception))
        other = ids["expiring_7d"]
        with self.assertRaises(Exception) as chk:   # CHECK: OTHER needs a note
            sql("INSERT INTO batch_review_flag (batch_id, reason, flagged_by) VALUES (%s, 'OTHER', 'x')", other)
        self.assertIn("3819", str(chk.exception))

        # manager sees both; staff "mine" filter
        open_ids = {f["flag_id"] for f in mg.ok("get", "/api/flags?status=OPEN")["data"]}
        self.assertTrue({f1["flag_id"], f2["flag_id"]} <= open_ids)
        self.assertEqual({f["flagged_by"] for f in st.ok("get", "/api/flags?mine=true")["data"]}, {EMAILS["staff"]})
        self.assertEqual(mg.ok("get", "/api/flags?mine=true")["count"], 0)

        # manager acts through the existing procedures; the flag reports it (read only)
        mg.ok("post", "/api/markdowns/run")
        self.assertEqual(st.ok("get", f"/api/flags/{f1['flag_id']}")["data"]["price_changes_since_flag"], 1)
        mg.ok("post", "/api/donations/match")
        d = st.ok("get", f"/api/flags/{f2['flag_id']}")["data"]
        self.assertEqual(d["latest_donation_status"], "PENDING_APPROVAL")
        mg.ok("post", f"/api/donations/{d['latest_donation_id']}/approve")
        self.assertEqual(st.ok("get", f"/api/flags/{f2['flag_id']}")["data"]["latest_donation_status"], "OFFERED")
        self.assertEqual(sql("SELECT status FROM batch_review_flag WHERE flag_id=%s", f2["flag_id"])[0][0], "OPEN")  # flag untouched

        # resolution by the manager; second resolve is a conflict; a new flag is then allowed
        r = mg.ok("post", f"/api/flags/{f1['flag_id']}/resolve", {"note": "Marked down to 50%"})["data"]
        self.assertEqual((r["status"], r["resolved_by"], r["resolution_note"]), ("RESOLVED", EMAILS["manager"], "Marked down to 50%"))
        self.assertIsNotNone(r["resolved_at"])
        self.assertEqual(mg.err("post", f"/api/flags/{f1['flag_id']}/resolve")[0], 409)
        self.assertEqual(mg.err("post", "/api/flags/99999999/resolve")[0], 404)
        again = st.ok("post", f"/api/batches/{milk}/flags", {"reason": "SLOW_MOVING"}, 201)["data"]
        self.assertNotEqual(again["flag_id"], f1["flag_id"])
        self.assertEqual(mg.ok("get", f"/api/flags?batch_id={milk}")["count"], 2)

        # flagging changed no inventory: quantities untouched by the flags themselves
        self.assertEqual(sql("SELECT qty_remaining FROM inventory_batch WHERE batch_id=%s", milk)[0][0], 18)


if __name__ == "__main__":
    unittest.main(verbosity=2)
