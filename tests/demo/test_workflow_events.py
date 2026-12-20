"""Phase 5.5 cross-role workflow through the API (DEMO PROFILE, fresh clone).

Prepare (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_review_flags.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_phase5_5.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --mysql-database restocker_test_demo_<x> --auth-db restocker_test_demo_<x>_auth
Run:
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_workflow_events.py

Direct SQL is used only for fixtures and assertions on the isolated clone (lowering a risk score to
prove the approval re-check, moving a pickup deadline into the past, reading events).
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
    sys.exit("run in the demo profile against a restocker_test_demo_* clone")

import app as app_module  # noqa: E402
import db_utils  # noqa: E402
from extensions import db as sa_db  # noqa: E402

CLIENT = app_module.app.test_client()
CONN = build_demo_db.connect()
CUR = CONN.cursor()
S = {}
EMAILS = {"manager": "manager@restocker.demo", "staff": "staff@restocker.demo", "ngo": "ngo@restocker.demo"}
PW = {"manager": "DEMO_MANAGER_PASSWORD", "staff": "DEMO_STAFF_PASSWORD", "ngo": "DEMO_NGO_PASSWORD"}


def sql(query, *args):
    CUR.execute(f"USE `{DB}`")
    CUR.execute(query, args or None)
    rows = CUR.fetchall() if CUR.description else CUR.rowcount
    CONN.commit()
    return rows


class User:
    def __init__(self, key):
        r = CLIENT.post("/api/auth/login", json={"email": EMAILS[key], "password": os.environ[PW[key]]})
        assert r.status_code == 200, r.get_data(as_text=True)
        body = r.get_json()["data"]
        self.token, self.user_id = body["access_token"], body["user"]["user_id"]

    def call(self, method, path, json=None):
        return getattr(CLIENT, method)(path, json=json, headers={"Authorization": f"Bearer {self.token}"})

    def ok(self, method, path, json=None, status=200):
        r = self.call(method, path, json)
        assert r.status_code == status, (path, r.status_code, r.get_data(as_text=True))
        return r.get_json()

    def err(self, method, path, json=None):
        r = self.call(method, path, json)
        body = r.get_json() or {}
        return r.status_code, body.get("error", {})


def events(where, *args):
    return sql("SELECT action, from_status, to_status, actor_role, actor_user_id, actor_email, donation_id, flag_id, detail "
               f"FROM workflow_event WHERE {where} ORDER BY event_id", *args)


def batch(batch_id):
    return sql("SELECT qty_remaining, qty_reserved, status, risk_score FROM inventory_batch WHERE batch_id=%s", batch_id)[0]


def new_batch(st, risk, days=4, qty=12):
    exp = (date.today() + timedelta(days=days)).isoformat()
    return st.ok("post", "/api/batches", {"product_id": 7, "qty_received": qty, "expiry_date": exp, "risk_score": risk}, 201)["data"]["batch_id"]


def setUpModule():
    S["demo_before"] = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    S["manager"], S["staff"], S["ngo"] = User("manager"), User("staff"), User("ngo")
    ids = dict(sql("SELECT scenario_key, batch_id FROM demo_scenario_batch"))
    S["rusk"], S["buns"], S["curd"] = ids["donation_accept"], ids["donation_reject"], ids["expiring_7d"]
    assert sql("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='workflow_event'", DB)[0][0] == 1


def tearDownModule():
    after = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    assert after == S["demo_before"], "restocker_demo changed!"
    print("\nrestocker_demo MySQL content unchanged: True")


class A_HappyPath(unittest.TestCase):
    def test_full_chain_events_inventory_and_visibility(self):
        mg, st, ngo = S["manager"], S["staff"], S["ngo"]
        b = S["rusk"]
        flag = st.ok("post", f"/api/batches/{b}/flags", {"reason": "HIGH_RISK", "note": "Shelf full"}, 201)["data"]
        fid = flag["flag_id"]

        elig = mg.ok("get", f"/api/batches/{b}/donation-eligibility")["data"]
        self.assertTrue(elig["eligible"])
        self.assertTrue(all(r["passed"] for r in elig["rules"]))

        before = batch(b)
        m = mg.ok("post", f"/api/batches/{b}/match", None, 201)["data"]
        d = m["donation"]
        self.assertEqual((m["donations_created"], d["status"], d["ngo_id"]), (1, "PENDING_APPROVAL", 6))
        self.assertEqual(batch(b), before)                                      # matching reserves nothing
        self.assertEqual(mg.err("post", f"/api/batches/{b}/match")[0], 409)     # open donation: not eligible again

        mg.ok("post", f"/api/donations/{d['donation_id']}/approve")
        self.assertEqual(batch(b)[1], before[1] + d["qty"])                     # approval reserves
        mid = batch(b)
        ngo.ok("post", f"/api/donations/{d['donation_id']}/accept")
        self.assertEqual(batch(b), mid)                                         # acceptance changes no inventory
        mg.ok("post", f"/api/donations/{d['donation_id']}/pickup", {"picked_up_qty": d["qty"]})
        self.assertEqual(batch(b)[:2], (mid[0] - d["qty"], mid[1] - d["qty"]))   # pickup deducts

        res = mg.ok("post", f"/api/flags/{fid}/resolve", {"outcome": "DONATION_OFFERED", "donation_id": d["donation_id"],
                                                          "note": "Matched and collected"})["data"]
        self.assertEqual((res["resolution_outcome"], res["resolution_donation_id"]), ("DONATION_OFFERED", d["donation_id"]))
        self.assertEqual(st.ok("get", f"/api/flags/{fid}")["data"]["resolved_by"], "Manager")   # no manager e-mail for staff
        self.assertEqual(mg.ok("get", f"/api/flags/{fid}")["data"]["resolved_by"], EMAILS["manager"])

        # Persisted events: one per real transition, with actor, role, previous and new status.
        ev = events("flag_id = %s OR donation_id = %s", fid, d["donation_id"])
        self.assertEqual([(e[0], e[1], e[2], e[3]) for e in ev], [
            ("FLAG_RAISED", None, "OPEN", "STAFF"),
            ("DONATION_MATCHED", None, "PENDING_APPROVAL", "MANAGER"),
            ("DONATION_OFFERED", "PENDING_APPROVAL", "OFFERED", "MANAGER"),
            ("DONATION_ACCEPTED", "OFFERED", "ACCEPTED", "NGO"),
            ("DONATION_PICKED_UP", "ACCEPTED", "PICKED_UP", "MANAGER"),
            ("FLAG_RESOLVED", "OPEN", "RESOLVED", "MANAGER"),
        ])
        users = {"STAFF": (S["staff"].user_id, EMAILS["staff"]), "MANAGER": (S["manager"].user_id, EMAILS["manager"]),
                 "NGO": (S["ngo"].user_id, EMAILS["ngo"])}
        for e in ev:
            self.assertEqual((e[4], e[5]), users[e[3]])
        self.assertEqual((ev[-1][6], ev[-1][8]), (d["donation_id"], "DONATION_OFFERED"))

        # Timelines by role.
        mtl = mg.ok("get", f"/api/workflow/events?flag_id={fid}")["data"]
        self.assertEqual([e["action"] for e in mtl], [e[0] for e in ev])
        self.assertEqual(mtl[0]["actor_email"], EMAILS["staff"])
        stl = st.ok("get", f"/api/workflow/events?flag_id={fid}")["data"]
        self.assertEqual([e["action"] for e in stl], [e[0] for e in ev])
        self.assertTrue(all("actor_email" not in e and "actor_user_id" not in e and "ngo_id" not in e for e in stl))
        self.assertEqual({e["actor_label"] for e in stl}, {"Staff", "Manager", "NGO"})
        ntl = ngo.ok("get", f"/api/workflow/events?donation_id={d['donation_id']}")["data"]
        self.assertEqual([e["action"] for e in ntl], ["DONATION_OFFERED", "DONATION_ACCEPTED", "DONATION_PICKED_UP"])
        self.assertEqual([e["actor_label"] for e in ntl], ["Manager", "Your NGO", "Manager"])
        self.assertTrue(all("actor_email" not in e for e in ntl))
        S["chain_donation"] = d["donation_id"]


class B_RulesAndIntegrity(unittest.TestCase):
    def test_ineligible_flag_is_refused_and_threshold_cannot_be_overridden(self):
        mg, st = S["manager"], S["staff"]
        b = S["curd"]                                                          # risk 0.20
        fid = st.ok("post", f"/api/batches/{b}/flags", {"reason": "SLOW_MOVING"}, 201)["data"]["flag_id"]
        risk = batch(b)[3]
        elig = mg.ok("get", f"/api/batches/{b}/donation-eligibility")["data"]
        self.assertFalse(elig["eligible"])
        self.assertEqual([r["rule"] for r in elig["rules"] if not r["passed"]], ["risk_ok"])
        n_before = sql("SELECT COUNT(*) FROM donation WHERE batch_id=%s", b)[0][0]
        code, error = mg.err("post", f"/api/batches/{b}/match")
        self.assertEqual(code, 409)
        self.assertEqual([r["rule"] for r in error["details"]["failed_rules"]], ["risk_ok"])
        for body in ({"risk_threshold": 0.1}, {"force": True}, {"override": True}):
            self.assertEqual(mg.err("post", f"/api/batches/{b}/match", body)[0], 400)
        self.assertEqual(sql("SELECT COUNT(*) FROM donation WHERE batch_id=%s", b)[0][0], n_before)
        self.assertEqual(batch(b)[3], risk)                                    # risk score untouched
        self.assertEqual(st.err("post", f"/api/batches/{b}/match")[0], 403)
        self.assertEqual(S["ngo"].err("post", f"/api/batches/{b}/match")[0], 403)
        self.assertEqual(st.err("get", f"/api/batches/{b}/donation-eligibility")[0], 403)
        mg.ok("post", f"/api/flags/{fid}/resolve", {"outcome": "NOT_ELIGIBLE"})
        self.assertEqual([e[0] for e in events("flag_id = %s", fid)], ["FLAG_RAISED", "FLAG_RESOLVED"])
        self.assertEqual(mg.err("post", f"/api/flags/{fid}/resolve", {"outcome": "NO_ACTION"})[0], 409)
        self.assertEqual(len(events("flag_id = %s", fid)), 2)                  # failed resolve wrote nothing
        self.assertEqual(mg.err("post", f"/api/flags/{fid}/resolve", {"outcome": "BOGUS"})[0], 400)

    def test_approval_rechecks_risk_immediately_before_reserving(self):
        mg = S["manager"]
        b = S["buns"]                                                          # risk 0.78
        d = mg.ok("post", f"/api/batches/{b}/match", None, 201)["data"]["donation"]
        sql("UPDATE inventory_batch SET risk_score = 0.65 WHERE batch_id = %s", b)   # fixture: risk drops after matching
        before = batch(b)
        code, error = mg.err("post", f"/api/donations/{d['donation_id']}/approve")
        self.assertEqual((code, error["message"]), (409, "Batch risk score is below the donation threshold (0.70)"))
        self.assertEqual(batch(b), before)                                     # nothing reserved
        self.assertEqual(sql("SELECT status FROM donation WHERE donation_id=%s", d["donation_id"])[0][0], "PENDING_APPROVAL")
        self.assertEqual([e[0] for e in events("donation_id = %s", d["donation_id"])], ["DONATION_MATCHED"])  # no OFFERED event
        mg.ok("post", f"/api/donations/{d['donation_id']}/cancel")             # clean up through the lifecycle

    def test_reject_releases_and_staff_never_sees_ngo_text(self):
        mg, st, ngo = S["manager"], S["staff"], S["ngo"]
        b = new_batch(st, 0.9)
        d = mg.ok("post", f"/api/batches/{b}/match", None, 201)["data"]["donation"]
        mg.ok("post", f"/api/donations/{d['donation_id']}/approve")
        ngo.ok("post", f"/api/donations/{d['donation_id']}/reject", {"reason": "No storage"})
        self.assertEqual(batch(b)[1], 0)
        ev = events("donation_id = %s", d["donation_id"])
        self.assertEqual((ev[-1][0], ev[-1][1], ev[-1][2], ev[-1][3], ev[-1][8]),
                         ("DONATION_REJECTED", "OFFERED", "REJECTED", "NGO", "No storage"))
        self.assertEqual(ngo.err("post", f"/api/donations/{d['donation_id']}/accept")[0], 409)
        self.assertEqual(len(events("donation_id = %s", d["donation_id"])), len(ev))   # failed accept wrote nothing
        stl = st.ok("get", f"/api/workflow/events?batch_id={b}")["data"]
        self.assertTrue(all(e["detail"] is None for e in stl if e["entity_type"] == "DONATION"))
        self.assertEqual(ngo.ok("get", f"/api/workflow/events?donation_id={d['donation_id']}")["data"][-1]["detail"], "No storage")

    def test_expiry_is_system_and_actor_never_leaks_through_the_pool(self):
        mg = S["manager"]
        b = new_batch(S["staff"], 0.9)
        d = mg.ok("post", f"/api/batches/{b}/match", None, 201)["data"]["donation"]
        mg.ok("post", f"/api/donations/{d['donation_id']}/approve")           # a MANAGER procedure call just ran
        sql("UPDATE donation SET pickup_by = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE donation_id=%s", d["donation_id"])
        with app_module.app.app_context():
            pool = sa_db.engine.pool
            conns = [sa_db.engine.raw_connection() for _ in range(pool.size())]
            try:
                for c in conns:                                                # every pooled connection is clean
                    cur = c.cursor()
                    cur.execute("SELECT @restocker_actor_role, @restocker_actor_email, @restocker_actor_user_id")
                    self.assertEqual(cur.fetchone(), (None, None, None))
            finally:
                for c in conns:
                    c.close()
            db_utils.call_procedure("sp_expire_donations")                    # no request: the daily-event path
        ev = events("donation_id = %s", d["donation_id"])
        self.assertEqual((ev[-1][0], ev[-1][1], ev[-1][2], ev[-1][3], ev[-1][4], ev[-1][5]),
                         ("DONATION_EXPIRED", "OFFERED", "EXPIRED", "SYSTEM", None, None))
        self.assertEqual(batch(b)[1], 0)

    def test_status_chains_are_consistent(self):
        for (did,) in sql("SELECT DISTINCT donation_id FROM workflow_event WHERE entity_type='DONATION'"):
            chain = events("donation_id = %s AND entity_type='DONATION'", did)
            for prev, cur in zip(chain, chain[1:]):
                self.assertEqual(cur[1], prev[2], f"donation {did}: {prev[0]} -> {cur[0]}")
            self.assertEqual(chain[-1][2], sql("SELECT status FROM donation WHERE donation_id=%s", did)[0][0])


class C_Scoping(unittest.TestCase):
    def test_role_scoping(self):
        mg, st, ngo = S["manager"], S["staff"], S["ngo"]
        other = sql("SELECT donation_id FROM donation WHERE ngo_id <> 6 AND offered_at IS NOT NULL LIMIT 1")[0][0]
        self.assertEqual(ngo.err("get", f"/api/workflow/events?donation_id={other}")[0], 404)
        self.assertEqual(ngo.err("get", f"/api/workflow/events?batch_id={S['rusk']}")[0], 403)
        self.assertEqual(st.err("get", f"/api/workflow/events?donation_id={S['chain_donation']}")[0], 403)
        self.assertEqual(mg.err("get", "/api/workflow/events")[0], 400)
        self.assertEqual(mg.err("get", f"/api/workflow/events?batch_id=1&flag_id=1")[0], 400)
        self.assertEqual(st.err("get", "/api/workflow/summary")[0], 403)
        summary = mg.ok("get", "/api/workflow/summary")["data"]
        self.assertIn("PICKED_UP", summary["donations_by_status"])
        self.assertTrue(summary["recent_events"])
        self.assertEqual(CLIENT.get("/api/workflow/events?batch_id=1").status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
