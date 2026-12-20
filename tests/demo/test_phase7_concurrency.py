"""Phase 7 concurrency and duplicate-submission tests on a restocker_test_demo_* clone.

Real parallelism: stored procedures are called from separate MySQL connections in threads, and API
requests are sent in parallel to a RUNNING threaded backend (PHASE7_API, e.g. http://127.0.0.1:5056)
connected to the same clone. The clone needs the scenarios, the flag table and the Phase 5.5 migration.

Run (repository root, backend virtualenv):
    (env) PHASE7_API=http://127.0.0.1:5056 PHASE7_DB=restocker_test_demo_<x> + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_phase7_concurrency.py
"""
import json
import os
import re
import sys
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "demo"))
import build_demo_db  # noqa: E402

API = os.environ.get("PHASE7_API", "")
DB = os.environ.get("PHASE7_DB", "")
if not re.fullmatch(r"restocker_test_demo_[a-z0-9_]+", DB) or not API:
    sys.exit("set PHASE7_DB=restocker_test_demo_* and PHASE7_API to a backend connected to it")
WORKERS = 8


def http(method, path, token=None, body=None):
    req = urllib.request.Request(f"{API}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def login(email, env):
    status, body = http("POST", "/api/auth/login", body={"email": email, "password": os.environ[env]})
    assert status == 200, body
    return body["data"]["access_token"]


def sql(query, *args):
    conn = build_demo_db.connect()
    try:
        cur = conn.cursor()
        cur.execute(f"USE `{DB}`")
        cur.execute(query, args or None)
        rows = cur.fetchall() if cur.description else cur.rowcount
        conn.commit()
        return rows
    finally:
        conn.close()


def parallel(fn, n=WORKERS):
    """Run fn(i) in n threads released at the same moment; return the results."""
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        barrier.wait()
        try:
            out[i] = fn(i)
        except Exception as error:          # noqa: BLE001 - recorded for the assertion
            out[i] = error
    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def call_proc(name, *args):
    conn = build_demo_db.connect()
    try:
        cur = conn.cursor()
        cur.execute(f"USE `{DB}`")
        cur.execute(f"CALL {name}({', '.join(['%s'] * len(args))})", args)
        while cur.nextset():
            pass
        conn.commit()
        return "ok"
    except Exception as error:              # noqa: BLE001
        return f"error {error.args[0]}"
    finally:
        conn.close()


S = {}


def setUpModule():
    h = urllib.request.urlopen(f"{API}/api/health", timeout=10)
    health = json.loads(h.read())["data"]
    assert health.get("database") == DB, f"backend at {API} is connected to {health.get('database')}, not {DB}"
    S["mgr"] = login("manager@restocker.demo", "DEMO_MANAGER_PASSWORD")
    S["staff"] = login("staff@restocker.demo", "DEMO_STAFF_PASSWORD")
    S["ngo"] = login("ngo@restocker.demo", "DEMO_NGO_PASSWORD")


def receive(qty, days=4, risk=0.9, product=7):
    exp = (date.today() + timedelta(days=days)).isoformat()
    status, body = http("POST", "/api/batches", S["staff"], {"product_id": product, "qty_received": qty, "expiry_date": exp, "risk_score": risk})
    assert status == 201, body
    return body["data"]["batch_id"]


def batch(b):
    return sql("SELECT qty_remaining, qty_reserved, status FROM inventory_batch WHERE batch_id=%s", b)[0]


def pending_for(b):
    status, body = http("POST", f"/api/batches/{b}/match", S["mgr"])
    assert status == 201, body
    return body["data"]["donation"]


class Concurrency(unittest.TestCase):
    def test_parallel_single_batch_matching_creates_one_donation(self):
        b = receive(10)
        results = parallel(lambda i: http("POST", f"/api/batches/{b}/match", S["mgr"])[0])
        self.assertEqual(results.count(201), 1, results)
        self.assertTrue(all(r == 409 for r in results if r != 201), results)
        self.assertEqual(sql("SELECT COUNT(*) FROM donation WHERE batch_id=%s AND status='PENDING_APPROVAL'", b)[0][0], 1)

    def test_parallel_approvals_reserve_exactly_once(self):
        b = receive(10)
        d = pending_for(b)
        results = parallel(lambda i: call_proc("sp_approve_donation", d["donation_id"], f"manager{i}@restocker.test"))
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(batch(b)[1], d["qty"])                                    # reserved once, not N times
        self.assertEqual(sql("SELECT status FROM donation WHERE donation_id=%s", d["donation_id"])[0][0], "OFFERED")
        events = sql("SELECT COUNT(*) FROM workflow_event WHERE donation_id=%s AND action='DONATION_OFFERED'", d["donation_id"])[0][0]
        self.assertEqual(events, 1)

    def test_accept_racing_cancel_leaves_consistent_reservation(self):
        b = receive(10)
        d = pending_for(b)
        self.assertEqual(http("POST", f"/api/donations/{d['donation_id']}/approve", S["mgr"])[0], 200)
        results = parallel(lambda i: (http("POST", f"/api/donations/{d['donation_id']}/accept", S["ngo"]) if i % 2 == 0
                                      else http("POST", f"/api/donations/{d['donation_id']}/cancel", S["mgr"]))[0])
        final = sql("SELECT status FROM donation WHERE donation_id=%s", d["donation_id"])[0][0]
        reserved = batch(b)[1]
        self.assertIn(final, ("ACCEPTED", "CANCELLED"))
        self.assertEqual(reserved, 0 if final == "CANCELLED" else d["qty"], (final, results))
        self.assertTrue(all(r in (200, 409) for r in results), results)

    def test_oversubscribed_parallel_sales_never_go_negative(self):
        product = 19                                                               # frozen peas: long-dated, few batches
        before = sql("SELECT COALESCE(SUM(qty_remaining - qty_reserved), 0) FROM inventory_batch WHERE product_id=%s "
                     "AND status IN ('ACTIVE','LOW_STOCK') AND (expiry_date IS NULL OR expiry_date >= CURDATE())", product)[0][0]
        self.assertGreater(before, 0)
        each = int(before) // 3 + 1                                                 # 8 x (total/3 + 1) > stock
        results = parallel(lambda i: http("POST", "/api/sales", S["staff"], {"product_id": product, "quantity": each, "channel": "IN_STORE"})[0])
        sold = results.count(201) * each
        self.assertLessEqual(sold, before)
        self.assertTrue(all(r in (201, 409) for r in results), results)
        self.assertGreaterEqual(results.count(409), 1)
        self.assertEqual(sql("SELECT COUNT(*) FROM inventory_batch WHERE qty_remaining < 0 OR qty_reserved < 0 "
                             "OR qty_reserved > qty_remaining")[0][0], 0)
        after = sql("SELECT COALESCE(SUM(qty_remaining - qty_reserved), 0) FROM inventory_batch WHERE product_id=%s "
                    "AND status IN ('ACTIVE','LOW_STOCK') AND (expiry_date IS NULL OR expiry_date >= CURDATE())", product)[0][0]
        self.assertEqual(after, before - sold)

    def test_duplicate_flag_submissions_create_one_flag(self):
        b = receive(6)
        results = parallel(lambda i: http("POST", f"/api/batches/{b}/flags", S["staff"], {"reason": "HIGH_RISK"})[0])
        self.assertEqual(results.count(201), 1, results)
        self.assertTrue(all(r == 409 for r in results if r != 201), results)
        self.assertEqual(sql("SELECT COUNT(*) FROM batch_review_flag WHERE batch_id=%s", b)[0][0], 1)
        self.assertEqual(sql("SELECT COUNT(*) FROM workflow_event WHERE batch_id=%s AND action='FLAG_RAISED'", b)[0][0], 1)

    def test_global_invariants(self):
        self.assertEqual(sql("SELECT COUNT(*) FROM inventory_batch WHERE qty_remaining < 0 OR qty_reserved < 0 "
                             "OR qty_reserved > qty_remaining")[0][0], 0)
        # Reserved stock equals the quantity of OFFERED/ACCEPTED donations, per batch.
        mismatch = sql("""SELECT b.batch_id FROM inventory_batch b LEFT JOIN (
                            SELECT batch_id, SUM(qty) q FROM donation WHERE status IN ('OFFERED','ACCEPTED') GROUP BY batch_id) d
                          ON d.batch_id = b.batch_id WHERE b.qty_reserved <> COALESCE(d.q, 0)""")
        self.assertEqual(mismatch, ())


if __name__ == "__main__":
    unittest.main(verbosity=2)
