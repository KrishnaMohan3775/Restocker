"""Focused donation-lifecycle and snapshot-timing tests (scratch database only).

Usage (repository root):
    backend/.venv/Scripts/python.exe -I tests/synthetic/test_donation_lifecycle.py restocker_test_<name>

* Creates ONE new database (name must start with restocker_test_ and must not
  exist; creation refuses existing names and nothing is ever dropped). The
  database is left in place.
* Builds schema / procedures / triggers from the working SQL files (no seed
  batches) plus the generator's synthetic tables.
* Drives every lifecycle step through the real procedures with a simulated
  clock (SET TIMESTAMP). Direct SQL is used only for what the generator itself
  does directly: receiving batches and setting the risk_score input.
* Uses the generator's own Simulator.update_risk / Simulator.snapshot for the
  risk-score timing test.
"""
import sys
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pymysql

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "synthetic"))

import db as syndb  # noqa: E402
from catalog import SYNTHETIC_TABLES  # noqa: E402
from config import SimConfig  # noqa: E402
from simulate import Simulator  # noqa: E402

import re  # noqa: E402

BUILD = ["db/schema.sql", "seed/seed_master_data.sql", "db/views.sql",
         "db/procedures.sql", "db/triggers.sql", "db/events.sql"]
D = date(2025, 6, 2)          # simulated day 0
EXPIRY = D + timedelta(days=4)


class SafetyStop(Exception):
    pass


class Adapter:
    """SynDB-compatible connection bound to one restocker_test_ scratch database."""

    def __init__(self, name):
        if not re.fullmatch(r"restocker_test_[a-z0-9_]+", name):
            raise SafetyStop(f"refusing database name {name!r}")
        server = syndb.connect()
        try:
            syndb._create(server.cursor(), name)       # refuses existing names (incl. concurrent creation)
        except syndb.SafetyError as error:
            raise SafetyStop(str(error)) from None
        finally:
            server.close()
        self.name = name
        self.conn = syndb.connect(database=name)
        self.cur = self.conn.cursor()
        self.assert_bound()

    def assert_bound(self):
        self.cur.execute("SELECT DATABASE()")
        if self.cur.fetchone()[0] != self.name:
            raise SafetyStop("connection not bound to the scratch database")

    def run_file(self, rel):
        for stmt in syndb.split_sql((REPO / rel).read_text(encoding="utf-8")):
            code = re.sub(r"--[^\n]*", "", stmt).strip()
            if re.fullmatch(r"USE\s+`?restocker`?", code, re.I) or re.match(r"SET\s+GLOBAL\b", code, re.I):
                continue
            if re.search(r"\bUSE\b", code, re.I) or re.search(r"\brestocker\b(?!_)", code, re.I):
                raise SafetyStop(f"{rel}: statement references another schema")
            self.q(stmt)

    def q(self, sql, args=None):
        self.assert_bound()
        self.cur.execute(sql, args)
        rows = self.cur.fetchall() if self.cur.description else self.cur.rowcount
        while self.cur.nextset():
            pass
        return rows

    def many(self, sql, rows):
        if rows:
            self.assert_bound()
            self.cur.executemany(sql, rows)

    def call(self, proc, *args):
        return self.q(f"CALL {proc}({', '.join(['%s'] * len(args))})", args)

    def clock(self, moment):
        self.cur.execute("SET TIMESTAMP = UNIX_TIMESTAMP(%s)", (moment.strftime("%Y-%m-%d %H:%M:%S"),))

    def clock_reset(self):
        self.cur.execute("SET TIMESTAMP = DEFAULT")


def at(day, hh, mm=0):
    DB.clock(datetime.combine(day, time(hh, mm)))


def batch(bid, pid, qty, expiry, risk=0.90, received=D):
    at(received, 7)
    DB.q("""INSERT INTO inventory_batch (batch_id, product_id, qty_received, qty_remaining, received_date, expiry_date,
              current_price, original_price, risk_score, status, qty_reserved)
            VALUES (%s, %s, %s, %s, %s, %s, 10.00, 10.00, %s, 'ACTIVE', 0)""", (bid, pid, qty, qty, received, expiry, risk))


def state(bid):
    return DB.q("SELECT qty_remaining, qty_reserved, status FROM inventory_batch WHERE batch_id=%s", (bid,))[0]


def donation_for(bid, status=None):
    sql = "SELECT donation_id, ngo_id, qty, status FROM donation WHERE batch_id=%s"
    args = [bid]
    if status:
        sql += " AND status=%s"
        args.append(status)
    rows = DB.q(sql + " ORDER BY donation_id DESC", tuple(args))
    return rows[0] if rows else None


def expect_error(errno, proc, *args):
    try:
        DB.call(proc, *args)
    except pymysql.err.MySQLError as error:
        return error.args[0] == errno
    return False


def setup_database(name):
    global DB
    DB = Adapter(name)                           # refuses existing names, never drops
    for rel in BUILD:
        DB.run_file(rel)
    DB.q("ALTER EVENT ev_daily_expiry_check DISABLE")
    for ddl in SYNTHETIC_TABLES:
        DB.q(ddl)
    # products 950-956: test-only, 1 kg (955: 0.5 kg); 950/953/954/955 Dairy, 951 Bakery, 952/956 Fresh Produce
    for pid, cat, w in [(950, 1, 1.0), (951, 2, 1.0), (952, 3, 1.0), (953, 1, 1.0), (954, 1, 1.0), (955, 1, 0.5), (956, 3, 1.0)]:
        DB.q("INSERT INTO product (product_id, name, base_price, unit_cost, reorder_level, category_id, supplier_id, unit_weight_kg) "
             "VALUES (%s, %s, 10.00, 6.00, 0, %s, 1, %s)", (pid, f"TEST lifecycle {pid}", cat, w))
    DB.q("""INSERT INTO ngo (ngo_id, name, capacity_kg_per_day, is_verified, accepts_categories) VALUES
            (701, 'TEST NGO A dairy 10kg', 10, 1, JSON_ARRAY('Dairy')),
            (702, 'TEST NGO B dairy 6kg', 6, 1, JSON_ARRAY('Dairy')),
            (703, 'TEST NGO C bakery 50kg', 50, 1, JSON_ARRAY('Bakery')),
            (704, 'TEST NGO D unverified', 100, 0, NULL)""")
    # Day 0 receipts (all expire on EXPIRY); X3 is a separate product so its sale is isolated.
    batch(5001, 950, 8, EXPIRY)    # X1
    batch(5002, 950, 8, EXPIRY)    # X2
    batch(5003, 951, 5, EXPIRY)    # Y1 bakery
    batch(5004, 952, 5, EXPIRY)    # Z1 fresh produce (no verified NGO accepts it)
    batch(5005, 953, 5, EXPIRY)    # X3


class TestDonationLifecycle(unittest.TestCase):
    """Tests run in order; each step builds on the procedures' real state."""

    def test_01_matching_capacity_and_category(self):
        at(D, 21)
        created = DB.call("sp_match_donations")[0][0]
        rows = {r[0]: r[1:] for r in DB.q("SELECT batch_id, ngo_id, qty, status FROM donation")}
        self.assertEqual(created, 4)
        self.assertEqual(rows[5001], (701, 8, "PENDING_APPROVAL"))      # highest-capacity Dairy NGO
        self.assertEqual(rows[5002], (701, 2, "PENDING_APPROVAL"))      # same NGO, capped by remaining 2 kg
        self.assertEqual(rows[5005], (702, 5, "PENDING_APPROVAL"))      # NGO A full -> next Dairy NGO
        self.assertEqual(rows[5003], (703, 5, "PENDING_APPROVAL"))      # Bakery only to the Bakery NGO
        self.assertNotIn(5004, rows)                                    # no verified NGO accepts Fresh Produce
        kg = DB.q("""SELECT d.ngo_id, SUM(d.qty * p.unit_weight_kg) FROM donation d JOIN inventory_batch b USING (batch_id)
                     JOIN product p ON p.product_id = b.product_id GROUP BY d.ngo_id""")
        caps = dict(DB.q("SELECT ngo_id, capacity_kg_per_day FROM ngo"))
        self.assertTrue(all(float(v) <= float(caps[n]) for n, v in kg))   # capacity at matching time
        self.assertNotIn(704, dict(kg))                                    # unverified NGO never matched
        self.assertTrue(all(state(b)[1] == 0 for b in (5001, 5002, 5003, 5005)))   # matching reserves nothing

    def test_02_approval_reserves_and_no_over_reservation(self):
        at(D, 21, 20)
        DB.call("sp_place_sale", 953, 3, "IN_STORE")                    # X3: 5 -> 2 unreserved
        at(D, 21, 30)
        for bid in (5001, 5002, 5003):
            DB.call("sp_approve_donation", donation_for(bid)[0], "test-manager")
        self.assertEqual([state(b)[1] for b in (5001, 5002, 5003)], [8, 2, 5])
        x3 = donation_for(5005)[0]
        self.assertTrue(expect_error(5409, "sp_approve_donation", x3, "test-manager"))   # 5 > 2 unreserved
        self.assertEqual(state(5005), (2, 0, "ACTIVE"))                  # nothing reserved
        DB.call("sp_cancel_donation", x3, "test-manager")               # PENDING -> CANCELLED
        self.assertEqual(donation_for(5005)[3], "CANCELLED")
        self.assertTrue(expect_error(5409, "sp_approve_donation", donation_for(5001)[0], "test-manager"))  # already OFFERED

    def test_03_rejection_releases(self):
        at(D + timedelta(days=1), 8, 15)
        DB.call("sp_reject_donation", donation_for(5001)[0], "No space")
        self.assertEqual(state(5001), (8, 0, "ACTIVE"))
        self.assertEqual(donation_for(5001)[3], "REJECTED")

    def test_04_cancel_offered_and_accepted_release(self):
        day = D + timedelta(days=1)
        at(day, 8, 16)
        DB.call("sp_accept_donation", donation_for(5003)[0])            # Y1 OFFERED -> ACCEPTED
        self.assertEqual(state(5003), (5, 5, "ACTIVE"))                  # acceptance changes no stock
        at(day, 8, 20)
        DB.call("sp_cancel_donation", donation_for(5002)[0], "test-manager")   # OFFERED -> CANCELLED
        DB.call("sp_cancel_donation", donation_for(5003)[0], "test-manager")   # ACCEPTED -> CANCELLED
        self.assertEqual((state(5002), state(5003)), ((8, 0, "ACTIVE"), (5, 0, "ACTIVE")))
        self.assertEqual({donation_for(b)[3] for b in (5002, 5003)}, {"CANCELLED"})

    def test_05_rematch_after_release_and_pickup_accounting(self):
        day = D + timedelta(days=1)
        at(day, 21)
        DB.call("sp_match_donations")                                   # released stock is eligible again
        x1 = donation_for(5001, "PENDING_APPROVAL")
        x2 = donation_for(5002, "PENDING_APPROVAL")
        self.assertEqual((x1[1:3], x2[1:3]), ((701, 8), (701, 2)))      # NGO A capacity free again
        at(day, 21, 30)
        DB.call("sp_approve_donation", x1[0], "test-manager")
        DB.call("sp_approve_donation", x2[0], "test-manager")
        at(day + timedelta(days=1), 8, 15)
        DB.call("sp_accept_donation", x1[0])
        DB.call("sp_accept_donation", x2[0])
        at(day + timedelta(days=1), 8, 30)
        DB.call("sp_complete_donation_pickup", x1[0], 8)
        self.assertEqual(state(5001), (0, 0, "DEPLETED"))                # remaining and reservation both deducted
        self.assertEqual(DB.q("SELECT picked_up_qty, status FROM donation WHERE donation_id=%s", (x1[0],))[0], (8, "PICKED_UP"))
        self.assertTrue(expect_error(5400, "sp_complete_donation_pickup", x2[0], 1))    # must equal donation qty

    def test_06_expiry_releases_accepted_reservation(self):
        x2 = donation_for(5002, "ACCEPTED")
        self.assertEqual(state(5002), (8, 2, "ACTIVE"))
        at(EXPIRY, 6)                                                   # deadline day: not yet expired
        DB.call("sp_expire_donations")
        self.assertEqual(donation_for(5002)[3], "ACCEPTED")
        at(EXPIRY + timedelta(days=1), 6)                               # 06:00 the day after pickup_by
        result = DB.call("sp_expire_donations")[0]
        # x2 (ACCEPTED, reserved) plus the two re-matches left PENDING on the same deadline
        self.assertEqual(result[0], 3)
        self.assertEqual(DB.q("SELECT status FROM donation WHERE donation_id=%s", (x2[0],))[0][0], "EXPIRED")
        self.assertEqual(DB.q("SELECT COUNT(*) FROM donation WHERE status='EXPIRED' AND approved_at IS NULL")[0][0], 2)
        self.assertEqual(state(5002)[:2], (8, 0))                       # reservation released, stock untouched

    def test_07_snapshot_after_release_and_risk_timing(self):
        # R: fully reserved by an approved donation; Q: sellable, never matched.
        day0 = D + timedelta(days=10)
        batch(5006, 955, 10, day0 + timedelta(days=5), risk=0.80, received=day0)
        batch(5007, 956, 10, day0 + timedelta(days=5), risk=0.0, received=day0)
        at(day0, 21)
        DB.call("sp_match_donations")
        r = donation_for(5006)
        self.assertEqual(r[1:4], (701, 10, "PENDING_APPROVAL"))
        at(day0, 21, 30)
        DB.call("sp_approve_donation", r[0], "test-manager")
        self.assertEqual(state(5006), (10, 10, "ACTIVE"))
        products = [{"product_id": 955, "category_id": 1, "base_price": 10.00},
                    {"product_id": 956, "category_id": 3, "base_price": 10.00}]
        cfg = SimConfig(seed=1, start_date=day0, days=30, product_ids=(1,), ngo_count=1)
        sim = Simulator(DB, cfg, products, log=lambda *a: None)
        day1 = day0 + timedelta(days=1)
        sim.update_risk(day1)                                           # 07:45: R not sellable -> skipped
        risk_745 = dict(DB.q("SELECT batch_id, risk_score FROM inventory_batch WHERE batch_id IN (5006, 5007)"))
        self.assertEqual(float(risk_745[5006]), 0.80)                   # unchanged (stale) for the reserved batch
        at(day1, 8, 15)
        DB.call("sp_reject_donation", r[0], "No space")                 # release after the 07:45 update
        sim.snapshot(day1)                                              # 08:55
        snap = {row[0]: row[1:] for row in DB.q("""SELECT batch_id, snapshot_at, qty_remaining, qty_reserved, qty_available, risk_score
                                                    FROM synthetic_batch_daily_snapshot WHERE snapshot_date=%s""", (day1,))}
        self.assertEqual(snap[5006][0], datetime.combine(day1, time(8, 55)))
        self.assertEqual(snap[5006][1:4], (10, 0, 10))                  # 08:55 quantities reflect the release
        self.assertEqual(snap[5006][4], risk_745[5006])                 # risk_score is the 07:45 value, not recomputed
        self.assertEqual(snap[5007][4], risk_745[5007])                 # sellable batch: copy of today's 07:45 value
        comment = DB.q("""SELECT COLUMN_COMMENT FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()
                          AND TABLE_NAME='synthetic_batch_daily_snapshot' AND COLUMN_NAME='risk_score'""")[0][0]
        self.assertIn("07:45", comment)

    def test_08_final_reservations_consistent(self):
        rows = DB.q("""SELECT b.batch_id, b.qty_reserved, COALESCE(SUM(CASE WHEN d.status IN ('OFFERED','ACCEPTED') THEN d.qty END), 0)
                       FROM inventory_batch b LEFT JOIN donation d USING (batch_id)
                       WHERE b.batch_id BETWEEN 5001 AND 5007 GROUP BY b.batch_id, b.qty_reserved""")
        self.assertTrue(all(int(res) == int(open_qty) for _, res, open_qty in rows), rows)
        statuses = {s for (s,) in DB.q("SELECT DISTINCT status FROM donation")}
        self.assertTrue(statuses >= {"REJECTED", "CANCELLED", "PICKED_UP", "EXPIRED"}, statuses)


DB = None


def main():
    if len(sys.argv) < 2 or not sys.argv[1].startswith("restocker_test_"):
        sys.exit("usage: test_donation_lifecycle.py <new scratch db starting with restocker_test_>")
    try:
        setup_database(sys.argv[1])
    except SafetyStop as stop:
        print("STOP:", stop)
        sys.exit(2)
    try:
        result = unittest.main(module=__name__, argv=[sys.argv[0], "-v"] + sys.argv[2:], exit=False).result
    finally:
        DB.clock_reset()
        DB.conn.close()
        print(f"scratch database left in place: {sys.argv[1]}")
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
