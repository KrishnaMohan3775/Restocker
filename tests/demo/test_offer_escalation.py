"""Phase 8 manager discount escalation through the API (DEMO PROFILE, fresh clone).

Prepare (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_review_flags.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_phase5_5.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/apply_offer_escalation.py --target restocker_test_demo_<x>
    backend/.venv/Scripts/python.exe -I demo/setup_demo_accounts.py --ngo-id 6 --mysql-database restocker_test_demo_<x> --auth-db restocker_test_demo_<x>_auth
Run:
    (env) RESTOCKER_PROFILE=demo DEMO_MYSQL_DATABASE=restocker_test_demo_<x>
          DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth + DEMO_*_PASSWORD
    backend/.venv/Scripts/python.exe -I tests/demo/test_offer_escalation.py

Every state change goes through the API. Direct SQL is used only on the isolated clone for assertions and
for three fixtures: moving a pickup deadline into the past (expiry path), lowering a risk score after an
offer closed (eligibility re-check), and trying to rewrite offer terms (to prove the lock trigger).
The concurrency test calls the procedure from separate MySQL connections in parallel threads.
"""
import os
import sys
import threading
import unittest
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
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
S = {}
EMAILS = {"manager": "manager@restocker.demo", "staff": "staff@restocker.demo", "ngo": "ngo@restocker.demo"}
PW = {"manager": "DEMO_MANAGER_PASSWORD", "staff": "DEMO_STAFF_PASSWORD", "ngo": "DEMO_NGO_PASSWORD"}
LEVELS = (50, 55, 60, 65, 70)
DAYS = iter(range(3, 40))            # a distinct expiry (= pickup date) per batch keeps NGO capacity free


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


def price(original, discount):
    return float((Decimal(str(original)) * (100 - discount) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def batch(batch_id):
    return sql("SELECT qty_remaining, qty_reserved, status, current_price, original_price FROM inventory_batch "
               "WHERE batch_id=%s", batch_id)[0]


def donations_of(batch_id):
    return sql("SELECT donation_id, status, qty, offer_unit_price, offer_discount_percent, offer_round, "
               "previous_donation_id FROM donation WHERE batch_id=%s ORDER BY donation_id", batch_id)


def new_batch(risk=0.85, days=None, qty=12, product_id=7):
    days = days if days is not None else next(DAYS)
    exp = (date.today() + timedelta(days=days)).isoformat()
    return S["staff"].ok("post", "/api/batches", {"product_id": product_id, "qty_received": qty, "expiry_date": exp,
                                                  "risk_score": risk}, 201)["data"]["batch_id"]


def offer(batch_id):
    """Match one batch and approve the recommendation: a round-1 OFFERED donation."""
    mg = S["manager"]
    d = mg.ok("post", f"/api/batches/{batch_id}/match", None, 201)["data"]["donation"]
    mg.ok("post", f"/api/donations/{d['donation_id']}/approve")
    return d["donation_id"]


def escalate(donation_id, discount, status=201):
    return S["manager"].ok("post", f"/api/donations/{donation_id}/escalate",
                           {"discount_percent": discount, "confirm": True}, status)


def setUpModule():
    S["demo_before"] = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    S["manager"], S["staff"], S["ngo"] = User("manager"), User("staff"), User("ngo")
    assert sql("SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s "
               "AND ROUTINE_NAME='sp_escalate_donation_offer'", DB)[0][0] == 1


def tearDownModule():
    after = {t: build_demo_db.content_hash(CUR, "restocker_demo", t) for t in build_demo_db.base_tables(CUR, "restocker_demo")}
    assert after == S["demo_before"], "restocker_demo changed!"
    print("\nrestocker_demo MySQL content unchanged: True")


class A_FullWorkflow(unittest.TestCase):
    def test_staff_manager_ngo_pickup_50_55_60_accept_pickup(self):
        mg, st, ngo = S["manager"], S["staff"], S["ngo"]
        b = new_batch(qty=10)
        original = batch(b)[4]

        # 1. Staff flag: review only. Eligibility is the database's, with or without the flag.
        elig_before = mg.ok("get", f"/api/batches/{b}/donation-eligibility")["data"]
        fid = st.ok("post", f"/api/batches/{b}/flags", {"reason": "HIGH_RISK", "note": "Escalation demo"}, 201)["data"]["flag_id"]
        elig_after = mg.ok("get", f"/api/batches/{b}/donation-eligibility")["data"]
        self.assertEqual(elig_before["rules"], elig_after["rules"])
        self.assertTrue(elig_after["eligible"])

        # 2-3. Manager matching + approval: round 1 at 50% of the ORIGINAL price, stock reserved.
        d1 = offer(b)
        row = mg.ok("get", f"/api/donations/{d1}")["data"]
        self.assertEqual((row["offer_discount_percent"], row["offer_round"], row["status"]), (50, 1, "OFFERED"))
        self.assertEqual(row["offer_unit_price"], price(original, 50))
        self.assertEqual(row["offer_original_price"], float(original))
        qty1 = row["qty"]
        self.assertEqual(batch(b)[1], qty1)

        # 4. The NGO sees discount and price; no linked donation ids (they may belong to other NGOs).
        mine = ngo.ok("get", f"/api/donations/{d1}")["data"]
        self.assertEqual((mine["offer_discount_percent"], mine["offer_unit_price"]), (50, price(original, 50)))
        self.assertNotIn("previous_donation_id", mine)
        self.assertNotIn("superseded_by_donation_id", mine)

        # Active offer: not escalatable.
        esc = mg.ok("get", f"/api/donations/{d1}/escalation")["data"]
        self.assertFalse(esc["eligible"])
        self.assertIn("still active", esc["reasons"][0])
        self.assertEqual(mg.err("post", f"/api/donations/{d1}/escalate", {"discount_percent": 55, "confirm": True})[0], 409)

        # 5. No acceptance: the NGO rejects (existing workflow); the reservation is released.
        ngo.ok("post", f"/api/donations/{d1}/reject", {"reason": "Too expensive"})
        self.assertEqual(batch(b)[1], 0)

        # 6. Slider data: exactly 50..70 in 5% steps, prices from the original price, only 55 selectable.
        esc = mg.ok("get", f"/api/donations/{d1}/escalation")["data"]
        self.assertTrue(esc["eligible"], esc["reasons"])
        self.assertEqual((esc["min_discount_percent"], esc["max_discount_percent"], esc["step_percent"]), (50, 70, 5))
        self.assertEqual(esc["allowed_discounts"], list(LEVELS))
        self.assertEqual([lv["offer_unit_price"] for lv in esc["levels"]], [price(original, d) for d in LEVELS])
        self.assertEqual([lv["discount_percent"] for lv in esc["levels"] if lv["selectable"]], [55])
        self.assertEqual((esc["current_discount_percent"], esc["next_discount_percent"]), (50, 55))

        # 6-7. Confirm 55%: a new linked round, OFFERED, reserved once.
        res = escalate(d1, 55)["data"]
        d2 = res["donation"]["donation_id"]
        self.assertEqual((res["donation"]["status"], res["donation"]["offer_round"], res["donation"]["offer_discount_percent"]),
                         ("OFFERED", 2, 55))
        self.assertEqual(res["donation"]["offer_unit_price"], price(original, 55))
        self.assertEqual(res["donation"]["previous_donation_id"], d1)
        self.assertEqual(res["previous"]["superseded_by_donation_id"], d2)
        self.assertEqual(res["previous"]["status"], "REJECTED")
        self.assertEqual(res["previous"]["offer_unit_price"], price(original, 50))      # history unchanged
        self.assertEqual(batch(b)[1], res["donation"]["qty"])
        self.assertEqual(sum(1 for r in donations_of(b) if r[1] in ("PENDING_APPROVAL", "OFFERED", "ACCEPTED")), 1)

        # The NGO sees the revised offer and the superseded round, distinguished.
        listing = {r["donation_id"]: r for r in ngo.ok("get", f"/api/donations?batch_id={b}")["data"]}
        self.assertEqual((listing[d1]["superseded_by_round"], listing[d2]["superseded_by_round"]), (2, None))
        self.assertEqual(listing[d2]["offer_discount_percent"], 55)
        self.assertEqual(ngo.err("post", f"/api/donations/{d1}/accept")[0], 409)      # obsolete round

        # Repeat of the same escalation request: refused, nothing changes.
        self.assertEqual(mg.err("post", f"/api/donations/{d1}/escalate", {"discount_percent": 55, "confirm": True})[0], 409)
        self.assertEqual(len(donations_of(b)), 2)

        # 8. Reject round 2, escalate to 60, NGO accepts round 3.
        ngo.ok("post", f"/api/donations/{d2}/reject")
        d3 = escalate(d2, 60)["data"]["donation"]["donation_id"]
        ngo.ok("post", f"/api/donations/{d3}/accept")
        self.assertEqual(ngo.err("post", f"/api/donations/{d3}/accept")[0], 409)      # never twice

        # 9. Accepted: terms locked, no further escalation or repricing.
        esc = mg.ok("get", f"/api/donations/{d3}/escalation")["data"]
        self.assertFalse(esc["eligible"])
        self.assertIn("locked", " ".join(esc["reasons"]))
        self.assertEqual(mg.err("post", f"/api/donations/{d3}/escalate", {"discount_percent": 65, "confirm": True})[0], 409)
        self.assertEqual(mg.err("post", f"/api/donations/{d2}/escalate", {"discount_percent": 60, "confirm": True})[0], 409)
        with self.assertRaises(Exception) as ctx:
            sql("UPDATE donation SET offer_unit_price = 0.01 WHERE donation_id = %s", d3)
        self.assertIn("locked", str(ctx.exception))
        CONN.rollback()

        # 10. Pickup: the only moment physical stock is deducted; impact counts it.
        before, impact = batch(b), mg.ok("get", "/api/reports/impact")["data"]
        qty3 = mg.ok("get", f"/api/donations/{d3}")["data"]["qty"]
        self.assertEqual(before[0], 10)
        p = mg.ok("post", f"/api/donations/{d3}/pickup", {"picked_up_qty": qty3})["data"]
        self.assertEqual((p["status"], p["offer_unit_price"], p["offer_discount_percent"]), ("PICKED_UP", price(original, 60), 60))
        self.assertEqual(batch(b)[:2], (before[0] - qty3, before[1] - qty3))
        after = mg.ok("get", "/api/reports/impact")["data"]
        self.assertEqual(after["completed_donations"], impact["completed_donations"] + 1)
        self.assertEqual(after["total_units_donated"], impact["total_units_donated"] + qty3)
        self.assertEqual(mg.err("post", f"/api/donations/{d3}/escalate", {"discount_percent": 65, "confirm": True})[0], 409)

        mg.ok("post", f"/api/flags/{fid}/resolve", {"outcome": "DONATION_OFFERED", "donation_id": d3, "note": "Accepted at 60%"})

        # Audit trail: every round recorded, the escalations with their terms.
        ev = sql("SELECT donation_id, action, to_status, actor_role, detail FROM workflow_event "
                 "WHERE donation_id IN (%s, %s, %s) ORDER BY event_id", d1, d2, d3)
        escalated = [e for e in ev if e[1] == "DONATION_ESCALATED"]
        self.assertEqual([(e[0], e[2], e[3]) for e in escalated], [(d2, "OFFERED", "MANAGER"), (d3, "OFFERED", "MANAGER")])
        self.assertIn("55% off", escalated[0][4])
        self.assertEqual([r[4] for r in donations_of(b)], [50, 55, 60])          # every round's terms kept


class B_Validation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = new_batch()
        cls.d = offer(cls.b)
        S["ngo"].ok("post", f"/api/donations/{cls.d}/reject")

    def test_invalid_values_rejected_and_nothing_created(self):
        mg = S["manager"]
        for body in ({"discount_percent": 52, "confirm": True}, {"discount_percent": 71, "confirm": True},
                     {"discount_percent": 75, "confirm": True}, {"discount_percent": 45, "confirm": True},
                     {"discount_percent": 50, "confirm": True}, {"discount_percent": 60, "confirm": True},
                     {"discount_percent": 55.5, "confirm": True}, {"discount_percent": "abc", "confirm": True},
                     {"discount_percent": 55}, {"discount_percent": 55, "confirm": False},
                     {"discount_percent": 55, "confirm": "yes"}, {"confirm": True},
                     {"discount_percent": 55, "confirm": True, "approved_by": "x"},
                     {"discount_percent": 55, "confirm": True, "price": 1}):
            self.assertEqual(mg.err("post", f"/api/donations/{self.d}/escalate", body)[0], 400, body)
        self.assertEqual(len(donations_of(self.b)), 1)
        self.assertEqual(batch(self.b)[1], 0)

    def test_procedure_rejects_invalid_values_directly(self):
        """The database enforces the levels even without the API in front of it."""
        for value, errno in ((52, 5400), (71, 5400), (50, 5400), (60, 5400), (None, 5400)):
            with self.assertRaises(Exception) as ctx:
                sql("CALL sp_escalate_donation_offer(%s, %s, 'direct-sql')", self.d, value)
            self.assertEqual(ctx.exception.args[0], errno, (value, ctx.exception.args))
        CONN.rollback()
        self.assertEqual(len(donations_of(self.b)), 1)

    def test_roles(self):
        for role in ("staff", "ngo"):
            self.assertEqual(S[role].err("post", f"/api/donations/{self.d}/escalate", {"discount_percent": 55, "confirm": True})[0], 403)
            self.assertEqual(S[role].err("get", f"/api/donations/{self.d}/escalation")[0], 403)
        self.assertEqual(S["manager"].err("get", "/api/donations/999999999/escalation")[0], 404)
        self.assertEqual(S["manager"].err("post", "/api/donations/999999999/escalate", {"discount_percent": 55, "confirm": True})[0], 404)


class C_FullLadderAndMaximum(unittest.TestCase):
    def test_50_55_60_65_70_then_stop(self):
        b = new_batch()
        original = batch(b)[4]
        d = offer(b)
        for level in LEVELS[1:]:
            S["ngo"].ok("post", f"/api/donations/{d}/reject")
            new = escalate(d, level)["data"]["donation"]
            self.assertEqual((new["offer_discount_percent"], new["offer_unit_price"]), (level, price(original, level)))
            d = new["donation_id"]
        S["ngo"].ok("post", f"/api/donations/{d}/reject")
        esc = S["manager"].ok("get", f"/api/donations/{d}/escalation")["data"]
        self.assertFalse(esc["eligible"])
        self.assertIsNone(esc["next_discount_percent"])
        self.assertIn("maximum", " ".join(esc["reasons"]))
        self.assertEqual(S["manager"].err("post", f"/api/donations/{d}/escalate", {"discount_percent": 70, "confirm": True})[0], 409)
        self.assertEqual(S["manager"].err("post", f"/api/donations/{d}/escalate", {"discount_percent": 75, "confirm": True})[0], 400)
        rounds = donations_of(b)
        self.assertEqual([(r[4], r[5]) for r in rounds], [(50, 1), (55, 2), (60, 3), (65, 4), (70, 5)])
        self.assertEqual([r[6] for r in rounds], [None] + [r[0] for r in rounds[:-1]])
        self.assertEqual(batch(b)[1], 0)


class D_IneligibleStates(unittest.TestCase):
    def test_pending_cancelled_and_superseded_by_fresh_match(self):
        mg = S["manager"]
        b = new_batch()
        pending = mg.ok("post", f"/api/batches/{b}/match", None, 201)["data"]["donation"]["donation_id"]
        self.assertEqual(mg.err("post", f"/api/donations/{pending}/escalate", {"discount_percent": 55, "confirm": True})[0], 409)
        mg.ok("post", f"/api/donations/{pending}/approve")
        mg.ok("post", f"/api/donations/{pending}/cancel")
        code, msg = mg.err("post", f"/api/donations/{pending}/escalate", {"discount_percent": 55, "confirm": True})
        self.assertEqual((code, "Cancelled" in msg), (409, True))
        self.assertFalse(mg.ok("get", f"/api/donations/{pending}/escalation")["data"]["eligible"])

        # A rejected round that a fresh match has replaced is not the current offer.
        d = offer(b)
        S["ngo"].ok("post", f"/api/donations/{d}/reject")
        fresh = mg.ok("post", f"/api/batches/{b}/match", None, 201)["data"]["donation"]
        self.assertEqual(fresh["offer_discount_percent"], 50)
        code, msg = mg.err("post", f"/api/donations/{d}/escalate", {"discount_percent": 55, "confirm": True})
        self.assertEqual((code, "superseded" in msg), (409, True))

    def test_eligibility_rules_unchanged(self):
        mg = S["manager"]
        low = new_batch(risk=0.65)
        self.assertEqual(mg.err("post", f"/api/batches/{low}/match")[0], 409)          # risk < 0.70 is never matched
        b = new_batch()
        d = offer(b)
        S["ngo"].ok("post", f"/api/donations/{d}/reject")
        sql("UPDATE inventory_batch SET risk_score = 0.65 WHERE batch_id = %s", b)       # fixture: risk dropped
        esc = mg.ok("get", f"/api/donations/{d}/escalation")["data"]
        self.assertFalse(esc["eligible"])
        self.assertTrue(any("0.70" in r for r in esc["reasons"]))
        code, msg = mg.err("post", f"/api/donations/{d}/escalate", {"discount_percent": 55, "confirm": True})
        self.assertEqual((code, "threshold" in msg), (409, True))
        self.assertEqual(len(donations_of(b)), 1)

    def test_expired_offer_can_be_escalated(self):
        mg = S["manager"]
        b = new_batch(days=next(DAYS) + 2)
        d = offer(b)
        sql("UPDATE donation SET pickup_by = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE donation_id = %s", d)  # fixture
        self.assertGreaterEqual(mg.ok("post", "/api/donations/expire")["data"]["expired_donations"], 1)
        self.assertEqual(sql("SELECT status FROM donation WHERE donation_id=%s", d)[0][0], "EXPIRED")
        self.assertEqual(batch(b)[1], 0)
        new = escalate(d, 55)["data"]["donation"]
        self.assertEqual((new["status"], new["offer_discount_percent"]), ("OFFERED", 55))
        self.assertEqual(new["pickup_by"], sql("SELECT expiry_date FROM inventory_batch WHERE batch_id=%s", b)[0][0].isoformat())
        self.assertEqual(batch(b)[1], new["qty"])


class E_Concurrency(unittest.TestCase):
    def test_parallel_escalations_advance_once(self):
        b = new_batch()
        d = offer(b)
        S["ngo"].ok("post", f"/api/donations/{d}/reject")
        results, lock = [], threading.Lock()

        def worker():
            conn = build_demo_db.connect()
            try:
                cur = conn.cursor()
                cur.execute(f"USE `{DB}`")
                cur.execute("CALL sp_escalate_donation_offer(%s, 55, 'manager@restocker.demo')", (d,))
                cur.fetchall()
                while cur.nextset():
                    pass
                outcome = "ok"
            except Exception as e:                          # noqa: BLE001
                outcome = e.args[0]
            finally:
                conn.close()
            with lock:
                results.append(outcome)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count("ok"), 1, results)
        self.assertTrue(all(r in ("ok", 5409, 1062) for r in results), results)
        rounds = donations_of(b)
        self.assertEqual([(r[1], r[4]) for r in rounds], [("REJECTED", 50), ("OFFERED", 55)])
        self.assertEqual(batch(b)[1], rounds[1][2])                      # reserved exactly once


class F_MarkdownExcludesReserved(unittest.TestCase):
    def test_markdown_skips_batch_with_escalated_offer(self):
        mg = S["manager"]
        b = new_batch(risk=0.8, days=2)                  # donation-eligible AND in the 2-day markdown tier
        d = offer(b)
        S["ngo"].ok("post", f"/api/donations/{d}/reject")
        escalate(d, 55)
        price_before = batch(b)[3]
        mg.ok("post", "/api/markdowns/run")
        self.assertEqual(batch(b)[3], price_before)       # reserved by the revised offer: not marked down
        control = new_batch(risk=0.8, days=2)
        mg.ok("post", "/api/markdowns/run")
        self.assertLess(batch(control)[3], batch(control)[4])   # the same tier without an offer is marked down


if __name__ == "__main__":
    unittest.main(verbosity=2)
