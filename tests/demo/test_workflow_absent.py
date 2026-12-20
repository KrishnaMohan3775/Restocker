"""Phase 5.5 compatibility: a database WITHOUT the Phase 5.5 migration (like the live `restocker`
database). Existing APIs must behave as before; the new workflow endpoints answer 503.

Prepare (repository root, backend virtualenv) — scenarios and the Phase 5.3 flag table, NOT Phase 5.5:
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_review_flags.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --mysql-database restocker_test_demo_<x> --auth-db restocker_test_demo_<x>_auth
Run:
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_workflow_absent.py
"""
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "demo"))

import build_demo_db  # noqa: E402

DB = os.environ.get("DEMO_MYSQL_DATABASE", "")
if os.environ.get("RESTOCKER_PROFILE") != "demo" or not DB.startswith("restocker_test_demo_"):
    sys.exit("run in the demo profile against a restocker_test_demo_* clone")

import app as app_module  # noqa: E402

CLIENT = app_module.app.test_client()
CONN = build_demo_db.connect()
CUR = CONN.cursor()
EMAILS = {"manager": "manager@restocker.demo", "staff": "staff@restocker.demo", "ngo": "ngo@restocker.demo"}
PW = {"manager": "DEMO_MANAGER_PASSWORD", "staff": "DEMO_STAFF_PASSWORD", "ngo": "DEMO_NGO_PASSWORD"}


def sql(query, *args):
    CUR.execute(f"USE `{DB}`")
    CUR.execute(query, args or None)
    return CUR.fetchall() if CUR.description else CUR.rowcount


def token(key):
    r = CLIENT.post("/api/auth/login", json={"email": EMAILS[key], "password": os.environ[PW[key]]})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.get_json()['data']['access_token']}"}


class Absent(unittest.TestCase):
    def test_existing_workflow_unchanged_and_new_endpoints_503(self):
        self.assertEqual(sql("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s "
                             "AND TABLE_NAME='workflow_event'", DB)[0][0], 0, "clone must NOT have Phase 5.5")
        mg, st, ngo = token("manager"), token("staff"), token("ngo")
        b = dict(sql("SELECT scenario_key, batch_id FROM demo_scenario_batch"))["donation_accept"]

        for path, h in ((f"/api/batches/{b}/donation-eligibility", mg), ("/api/workflow/summary", mg),
                        (f"/api/workflow/events?batch_id={b}", st)):
            r = CLIENT.get(path, headers=h)
            self.assertEqual(r.status_code, 503, path)
            self.assertIn("not installed", r.get_json()["error"]["message"])
        self.assertEqual(CLIENT.post(f"/api/batches/{b}/match", headers=mg).status_code, 503)

        # Phase 5.3 flags and the Phase 2 lifecycle work exactly as before.
        r = CLIENT.post(f"/api/batches/{b}/flags", json={"reason": "HIGH_RISK"}, headers=st)
        self.assertEqual(r.status_code, 201)
        flag = r.get_json()["data"]
        self.assertIsNone(flag["resolution_outcome"])
        self.assertEqual(CLIENT.post("/api/donations/match", headers=mg).status_code, 200)
        d = CLIENT.get(f"/api/donations?status=PENDING_APPROVAL&batch_id={b}", headers=mg).get_json()["data"][0]
        for path, h, body in ((f"/api/donations/{d['donation_id']}/approve", mg, None),
                              (f"/api/donations/{d['donation_id']}/accept", ngo, None),
                              (f"/api/donations/{d['donation_id']}/pickup", mg, {"picked_up_qty": d["qty"]})):
            self.assertEqual(CLIENT.post(path, json=body, headers=h).status_code, 200, path)
        self.assertEqual(CLIENT.post(f"/api/flags/{flag['flag_id']}/resolve", json={"outcome": "NO_ACTION"},
                                     headers=mg).status_code, 503)                   # outcome needs Phase 5.5
        r = CLIENT.post(f"/api/flags/{flag['flag_id']}/resolve", json={"note": "done"}, headers=mg)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(CLIENT.get(f"/api/flags/{flag['flag_id']}", headers=st).get_json()["data"]["resolved_by"], "Manager")
        self.assertEqual(CLIENT.get(f"/api/donations/{d['donation_id']}", headers=ngo).get_json()["data"]["status"], "PICKED_UP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
