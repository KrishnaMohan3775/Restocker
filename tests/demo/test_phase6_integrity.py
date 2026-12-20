"""Phase 6 data-integrity checks through the API (DEMO PROFILE, fresh restocker_test_demo_p6* clone).

Prepare (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_review_flags.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_phase5_5.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --mysql-database restocker_test_demo_<x> --auth-db restocker_test_demo_<x>_auth
Run:
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_phase6_integrity.py

All state changes go through the existing API (receive batch, FEFO sale, match, approve, accept,
reject, cancel, pickup, markdowns). Direct SQL is only used to read state, and in one case to move an
expiry date (the approval expiry re-check) on the isolated clone.
"""
import os
import re
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "demo"))

import build_demo_db  # noqa: E402

DB = os.environ.get("DEMO_MYSQL_DATABASE", "")
if os.environ.get("RESTOCKER_PROFILE") != "demo" or not re.fullmatch(r"restocker_test_demo_p6[a-z0-9_]*", DB):
    sys.exit("run in the demo profile against a restocker_test_demo_p6* clone")

import app as app_module  # noqa: E402

CLIENT = app_module.app.test_client()
CONN = build_demo_db.connect()
CUR = CONN.cursor()
S = {}
EMAILS = {"manager": "manager@restocker.demo", "staff": "staff@restocker.demo", "ngo": "ngo@restocker.demo"}
PW = {"manager": "DEMO_MANAGER_PASSWORD", "staff": "DEMO_STAFF_PASSWORD", "ngo": "DEMO_NGO_PASSWORD"}
PROTECTED = ("restocker", "restocker_demo", "restocker_synthetic_v2")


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


def batch(b):
    return S["manager"].ok("get", f"/api/batches/{b}")["data"]


def receive(product, qty, days, risk):
    exp = (date.today() + timedelta(days=days)).isoformat()
    return S["staff"].ok("post", "/api/batches", {"product_id": product, "qty_received": qty, "expiry_date": exp,
                                                   "risk_score": risk}, 201)["data"]["batch_id"]


def match(b):
    return S["manager"].ok("post", f"/api/batches/{b}/match", None, 201)["data"]["donation"]


def events(donation_id):
    return [r[0] for r in sql("SELECT action FROM workflow_event WHERE donation_id=%s ORDER BY event_id", donation_id)]


def setUpModule():
    S["protected"] = {db: {t: build_demo_db.content_hash(CUR, db, t) for t in build_demo_db.base_tables(CUR, db)}
                      for db in PROTECTED}
    S["manager"], S["staff"], S["ngo"] = User("manager"), User("staff"), User("ngo")


def tearDownModule():
    for db, before in S["protected"].items():
        after = {t: build_demo_db.content_hash(CUR, db, t) for t in build_demo_db.base_tables(CUR, db)}
        assert after == before, f"{db} changed!"
    print(f"\nprotected MySQL databases unchanged: {', '.join(PROTECTED)}")


class A_Approval(unittest.TestCase):
    def test_insufficient_stock_at_approval(self):
        """A FEFO sale after matching leaves fewer unreserved units than the pending donation: approval refuses."""
        mg, st = S["manager"], S["staff"]
        x = receive(7, 12, 2, 0.9)
        d = match(x)
        target = batch(x)
        # Sellable product-7 batches that FEFO consumes before x (expiry, received_date, batch_id).
        rows = [b for s in ("ACTIVE", "LOW_STOCK") for b in mg.ok("get", f"/api/batches?product_id=7&status={s}")["data"]]
        key = lambda b: (b["expiry_date"] or "9999-12-31", b["received_date"], b["batch_id"])  # noqa: E731
        before = sum(b["qty_available"] for b in rows if b["qty_available"] > 0
                     and (b["expiry_date"] is None or b["expiry_date"] >= date.today().isoformat()) and key(b) < key(target))
        qty = before + target["qty_available"] - (d["qty"] - 1)
        st.ok("post", "/api/sales", {"product_id": 7, "quantity": qty, "channel": "IN_STORE"}, 201)
        self.assertEqual(batch(x)["qty_available"], d["qty"] - 1)
        code, msg = mg.err("post", f"/api/donations/{d['donation_id']}/approve")
        self.assertEqual((code, msg), (409, "Insufficient unreserved inventory"))
        self.assertEqual(batch(x)["qty_reserved"], 0)
        self.assertEqual(events(d["donation_id"]), ["DONATION_MATCHED"])                  # refused: no event
        mg.ok("post", f"/api/donations/{d['donation_id']}/cancel")

    def test_expiry_recheck_at_approval(self):
        mg = S["manager"]
        x = receive(7, 8, 3, 0.9)
        d = match(x)
        sql("UPDATE inventory_batch SET expiry_date = DATE_ADD(CURDATE(), INTERVAL 1 DAY) WHERE batch_id=%s", x)
        code, msg = mg.err("post", f"/api/donations/{d['donation_id']}/approve")
        self.assertEqual((code, msg), (409, "Batch no longer meets donation eligibility"))
        self.assertEqual(batch(x)["qty_reserved"], 0)
        mg.ok("post", f"/api/donations/{d['donation_id']}/cancel")


class B_Reservations(unittest.TestCase):
    def test_reservation_only_deducted_at_pickup_and_released_by_reject_and_cancel(self):
        mg, ngo = S["manager"], S["ngo"]
        lifecycle = {}
        for path in ("pickup", "reject", "cancel_offered", "cancel_accepted"):
            x = receive(7, 10, 4, 0.9)
            d = match(x)
            start = batch(x)
            mg.ok("post", f"/api/donations/{d['donation_id']}/approve")
            self.assertEqual((batch(x)["qty_remaining"], batch(x)["qty_reserved"]), (start["qty_remaining"], d["qty"]))
            if path in ("pickup", "cancel_accepted"):
                ngo.ok("post", f"/api/donations/{d['donation_id']}/accept")
                self.assertEqual((batch(x)["qty_remaining"], batch(x)["qty_reserved"]), (start["qty_remaining"], d["qty"]))
            if path == "pickup":
                mg.ok("post", f"/api/donations/{d['donation_id']}/pickup", {"picked_up_qty": d["qty"]})
                expect = (start["qty_remaining"] - d["qty"], 0)
            elif path == "reject":
                ngo.ok("post", f"/api/donations/{d['donation_id']}/reject", {"reason": "No space"})
                expect = (start["qty_remaining"], 0)
            else:
                mg.ok("post", f"/api/donations/{d['donation_id']}/cancel")
                expect = (start["qty_remaining"], 0)
            self.assertEqual((batch(x)["qty_remaining"], batch(x)["qty_reserved"]), expect, path)
            lifecycle[path] = events(d["donation_id"])[-1]
        self.assertEqual(lifecycle, {"pickup": "DONATION_PICKED_UP", "reject": "DONATION_REJECTED",
                                     "cancel_offered": "DONATION_CANCELLED", "cancel_accepted": "DONATION_CANCELLED"})

    def test_markdown_excludes_reserved_stock(self):
        mg = S["manager"]
        reserved = receive(7, 10, 2, 0.9)          # markdown tier (<= 2 days, risk >= 0.50) AND donation-eligible
        free = receive(6, 10, 2, 0.9)              # same tier, no donation
        d = match(reserved)
        mg.ok("post", f"/api/donations/{d['donation_id']}/approve")
        before = {b: batch(b)["current_price"] for b in (reserved, free)}
        mg.ok("post", "/api/markdowns/run")
        self.assertEqual(batch(reserved)["current_price"], before[reserved])          # skipped: reserved stock
        self.assertAlmostEqual(batch(free)["current_price"], round(batch(free)["original_price"] * 0.65, 2), places=2)
        changed = [r["batch_id"] for r in mg.ok("get", f"/api/price-changes?batch_id={reserved}")["data"]]
        self.assertEqual(changed, [])
        mg.ok("post", f"/api/donations/{d['donation_id']}/cancel")


class C_Impact(unittest.TestCase):
    def test_impact_counts_only_picked_up(self):
        mg, ngo = S["manager"], S["ngo"]
        impact = lambda: mg.ok("get", "/api/reports/impact")["data"]  # noqa: E731
        ngo_units = lambda: sum(x["picked_up_qty"] for x in ngo.ok("get", "/api/donations?status=PICKED_UP")["data"])  # noqa: E731
        base, base_ngo = impact(), ngo_units()
        x = receive(7, 9, 4, 0.9)
        d = match(x)
        for step in ("approve", "accept"):
            (mg if step == "approve" else ngo).ok("post", f"/api/donations/{d['donation_id']}/{step}")
            self.assertEqual(impact(), base, step)
            self.assertEqual(ngo_units(), base_ngo, step)
        mg.ok("post", f"/api/donations/{d['donation_id']}/pickup", {"picked_up_qty": d["qty"]})
        after = impact()
        self.assertEqual(after["total_units_donated"], base["total_units_donated"] + d["qty"])
        self.assertEqual(after["completed_donations"], base["completed_donations"] + 1)
        self.assertEqual(ngo_units(), base_ngo + d["qty"])


class D_MLIsolation(unittest.TestCase):
    def test_ml_endpoints_never_write_operational_risk(self):
        mg, st = S["manager"], S["staff"]
        snap = sql("SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id")
        for user in (mg, st):
            for path in ("/api/risk/batches", "/api/risk/batches?set=evaluation", "/api/risk/batches?predicted_unsold=true",
                         "/api/forecasts/demand", "/api/forecasts/demand?model=all", "/api/risk/batches?batch_id=3378"):
                body = user.ok("get", path)
                self.assertTrue(body.get("is_synthetic"), path)
        self.assertEqual(sql("SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id"), snap)
        # Static: no backend code path updates inventory_batch.risk_score (only the receive-batch INSERT sets it).
        offenders = []
        for f in list((REPO / "backend").glob("*.py")) + [REPO / "db" / "procedures.sql", REPO / "db" / "triggers.sql"]:
            text = re.sub(r"\s+", " ", f.read_text(encoding="utf-8"))
            for m in re.finditer(r"UPDATE\s+`?inventory_batch`?\s+SET\s+(.{0,400}?)(?:WHERE|;)", text, re.I):
                if re.search(r"\brisk_score\s*=", m.group(1), re.I):
                    offenders.append(f.name)
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
