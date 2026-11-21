"""Phase 2A essential database tests (scratch database only).

Creates a NEW scratch database, builds it from the working SQL files and
runs the 6 essential Phase 2A tests.

Usage (repository root, backend virtualenv):

    backend/.venv/Scripts/python.exe -I tests/database/test_phase2a.py restocker_test_2a2

Safety:
  * The database name must start with `restocker_test`; `restocker` is refused.
  * Refuses to run if the database already exists. Never drops a database.
  * Every statement first checks SELECT DATABASE() is the scratch database.
  * Script statements naming the live `restocker` schema abort the run
    (`USE restocker;` lines in seed files and SET GLOBAL are skipped).
  * Nothing runs on import.
Exit code: 0 all pass, 1 failures, 2 safety stop.
"""
import re
import sys
import time
from pathlib import Path

import pymysql
from sqlalchemy.engine.url import make_url

__test__ = False

REPO = Path(__file__).resolve().parents[2]
BUILD_ORDER = ["db/schema.sql", "seed/seed_master_data.sql", "seed/seed_inventory_batches.sql",
               "db/views.sql", "db/procedures.sql", "db/triggers.sql", "db/events.sql"]
SQL_MODE = ("ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
            "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION")


class SafetyStop(Exception):
    pass


def split_sql(text):
    delim, buf, out = ";", [], []
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"^\s*DELIMITER\s+(\S+)\s*$", line, re.I)
        if m:
            delim = m.group(1)
            continue
        buf.append(line)
        joined = "\n".join(buf)
        if joined.rstrip().endswith(delim):
            stmt = joined.rstrip()[: -len(delim)].strip("\n")
            if stmt.strip():
                out.append(stmt)
            buf = []
    return out


class ScratchDB:
    def __init__(self, name):
        if name == "restocker" or not re.fullmatch(r"restocker_test[a-z0-9_]*", name):
            raise SafetyStop(f"refusing database name {name!r}")
        self.name = name
        sys.path.insert(0, str(REPO / "backend"))
        from config import Config  # noqa: E402
        url = make_url(Config.SQLALCHEMY_DATABASE_URI)
        self.cfg = dict(host=url.host or "localhost", port=url.port or 3306, user=url.username,
                        password=url.password or "", charset="utf8mb4", autocommit=True)
        srv = pymysql.connect(**self.cfg)
        try:
            c = srv.cursor()
            c.execute("SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s", (name,))
            if c.fetchone():
                raise SafetyStop(f"{name} already exists; not reusing or dropping it")
            c.execute(f"CREATE DATABASE `{name}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        finally:
            srv.close()
        self.conn = pymysql.connect(database=name, **self.cfg)
        self.cur = self.conn.cursor()
        self.q("SET NAMES utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        self.q("SET SESSION sql_mode = %s", SQL_MODE)

    def q(self, sql, *args):
        self.cur.execute("SELECT DATABASE()")
        if self.cur.fetchone()[0] != self.name:
            raise SafetyStop("wrong database selected")
        self.cur.execute(sql, args or None)
        rows = self.cur.fetchall() if self.cur.description else self.cur.rowcount
        while self.cur.nextset():
            pass
        return rows

    def run_file(self, rel):
        n = 0
        for stmt in split_sql((REPO / rel).read_text(encoding="utf-8")):
            code = re.sub(r"--[^\n]*", "", stmt).strip()
            if re.fullmatch(r"USE\s+`?restocker`?", code, re.I) or re.match(r"SET\s+GLOBAL\b", code, re.I):
                continue
            if re.search(r"\bUSE\b", code, re.I) or re.search(r"\brestocker\b(?!_)", code, re.I):
                raise SafetyStop(f"{rel}: statement names another schema")
            self.q(stmt)
            n += 1
        print(f"  {rel}: {n} statements")


def main(name):
    db = ScratchDB(name)
    q = db.q
    results = []

    def check(tid, desc, cond, detail=""):
        results.append(bool(cond))
        print(f"  {'PASS' if cond else 'FAIL'} {tid} {desc}" + ("" if cond else f"  -> {detail}"))

    def call(proc, *args):
        try:
            return ("ok", q(f"CALL {proc}({', '.join(['%s'] * len(args))})", *args))
        except pymysql.err.MySQLError as e:
            return ("err", e.args[0], e.args[1])

    def batch(bid, product, remaining, expiry=3, received=-5, risk=0.80):
        q("""INSERT INTO inventory_batch (batch_id, product_id, qty_received, qty_remaining,
                 received_date, expiry_date, current_price, original_price, risk_score, status)
             VALUES (%s, %s, %s, %s, DATE_ADD(CURDATE(), INTERVAL %s DAY),
                     DATE_ADD(CURDATE(), INTERVAL %s DAY), 10.00, 10.00, %s, 'ACTIVE')""",
          bid, product, remaining, remaining, received, expiry, risk)

    def pending(did, bid, qty, ngo=800, pickup=3):
        q("""INSERT INTO donation (donation_id, batch_id, ngo_id, qty, status, pickup_by)
             VALUES (%s, %s, %s, %s, 'PENDING_APPROVAL', DATE_ADD(CURDATE(), INTERVAL %s DAY))""",
          did, bid, ngo, qty, pickup)

    def approve(did):
        r = call("sp_approve_donation", did, "mgr")
        assert r[0] == "ok", r

    def accept(did):
        r = call("sp_accept_donation", did)
        assert r[0] == "ok", r

    B = lambda bid: q("SELECT qty_remaining, qty_reserved, status FROM inventory_batch WHERE batch_id=%s", bid)[0]  # noqa: E731
    D = lambda did: q("SELECT status FROM donation WHERE donation_id=%s", did)[0][0]  # noqa: E731

    try:
        print("== Build", name)
        for rel in BUILD_ORDER:
            db.run_file(rel)
        q("ALTER EVENT ev_daily_expiry_check DISABLE")
        # Fixtures: 900 = 1 kg units (matchable); 901/902 = no weight (never matched)
        for pid, w in [(900, "1.000"), (901, None), (902, None)]:
            q("INSERT INTO product (product_id, name, base_price, unit_cost, reorder_level, category_id, "
              "supplier_id, unit_weight_kg) VALUES (%s, 'TEST product', 10.00, 6.00, 0, 1, 1, %s)", pid, w)
        q("INSERT INTO ngo (ngo_id, name, capacity_kg_per_day, is_verified) VALUES "
          "(800, 'TEST NGO A', 10, 1), (801, 'TEST NGO B', 5, 1)")

        # ---- 1. no NGO overbooking across batches
        print("\n== 1. NGO capacity across batches")
        for bid in (51001, 51002, 51003):
            batch(bid, 900, 8, expiry=3)
        r = call("sp_match_donations")
        booked = q("""SELECT d.ngo_id, SUM(d.qty * p.unit_weight_kg), COUNT(*)
                      FROM donation d JOIN inventory_batch b USING (batch_id) JOIN product p USING (product_id)
                      WHERE d.batch_id IN (51001, 51002, 51003) GROUP BY d.ngo_id ORDER BY d.ngo_id""")
        booked = {int(n): (float(kg), c) for n, kg, c in booked}
        check("1a", "match runs and creates 3 PENDING donations", r[0] == "ok" and r[1][0][0] == 3
              and q("SELECT COUNT(*) FROM donation WHERE batch_id IN (51001,51002,51003) AND status='PENDING_APPROVAL'")[0][0] == 3, (r, booked))
        check("1b", "NGO A booked <= 10 kg, NGO B <= 5 kg", booked.get(800, (0,))[0] <= 10 and booked.get(801, (0,))[0] <= 5, booked)
        check("1c", "overflow went to NGO B (A=10 kg, B=5 kg)", booked.get(800, (0,))[0] == 10 and booked.get(801, (0,))[0] == 5, booked)
        r = call("sp_match_donations")
        check("1d", "second run creates nothing (no duplicates)", r[0] == "ok" and r[1][0][0] == 0, r)

        # ---- 2. expiry releases only the expiring donations' reservations
        print("\n== 2. Expiry reservation ownership")
        batch(52001, 901, 10)
        batch(52002, 901, 10)
        pending(72001, 52001, 4); pending(72002, 52001, 3)
        pending(72003, 52002, 4); pending(72004, 52002, 3)
        for d in (72001, 72002, 72003, 72004):
            approve(d)
        check("2a", "setup: both batches reserve 7", B(52001)[1] == 7 and B(52002)[1] == 7, (B(52001), B(52002)))
        q("UPDATE inventory_batch SET qty_reserved = 5 WHERE batch_id = 52002")   # simulate a bad record
        q("UPDATE donation SET pickup_by = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE donation_id IN (72001, 72003)")
        r = call("sp_expire_donations")
        check("2b", "result: 2 expired, 2 batches, 6 units released, 1 inconsistent",
              r[0] == "ok" and r[1][0] == (2, 2, 6, 1), r)
        check("2c", "consistent batch: 7 -> 3 reserved, valid donation still OFFERED",
              B(52001) == (10, 3, "ACTIVE") and D(72001) == "EXPIRED" and D(72002) == "OFFERED", (B(52001), D(72002)))
        check("2d", "inconsistent batch: valid donation keeps its 3 reserved units",
              B(52002) == (10, 3, "ACTIVE") and D(72003) == "EXPIRED" and D(72004) == "OFFERED", B(52002))
        r = call("sp_expire_donations")
        check("2e", "second run is a no-op", r[0] == "ok" and r[1][0] == (0, 0, 0, 0), r)

        # ---- 3. lifecycle regression
        print("\n== 3. Donation lifecycle")
        batch(53001, 901, 10); pending(73001, 53001, 10); approve(73001); accept(73001)
        check("3a", "accept does not change inventory", B(53001) == (10, 10, "ACTIVE"), B(53001))
        r = call("sp_complete_donation_pickup", 73001, 10)
        check("3b", "full pickup -> 0 remaining, 0 reserved, DEPLETED", r[0] == "ok" and B(53001) == (0, 0, "DEPLETED"), (r, B(53001)))
        batch(53002, 901, 20); pending(73002, 53002, 10); approve(73002); accept(73002)
        r = call("sp_complete_donation_pickup", 73002, 10)
        check("3c", "partial pickup -> 10 remaining, ACTIVE", r[0] == "ok" and B(53002) == (10, 0, "ACTIVE"), (r, B(53002)))
        batch(53003, 901, 10); pending(73003, 53003, 5); approve(73003); accept(73003)
        q("UPDATE inventory_batch SET status = 'EXPIRED' WHERE batch_id = 53003")
        r = call("sp_complete_donation_pickup", 73003, 5)
        check("3d", "pickup on EXPIRED-status batch -> 5409, unchanged", r[0] == "err" and r[1] == 5409 and B(53003) == (10, 5, "EXPIRED"), r)
        batch(53004, 901, 10, received=-6); pending(73004, 53004, 5); approve(73004); accept(73004)
        q("UPDATE inventory_batch SET expiry_date = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE batch_id = 53004")
        r = call("sp_complete_donation_pickup", 73004, 5)
        check("3e", "pickup on batch past expiry_date -> 5409, unchanged", r[0] == "err" and r[1] == 5409 and B(53004)[:2] == (10, 5), r)
        r = call("sp_complete_donation_pickup", 999999, 1)
        check("3f", "nonexistent donation -> 5404", r[0] == "err" and r[1] == 5404, r)
        batch(53005, 901, 10); pending(73005, 53005, 2)
        r = call("sp_cancel_donation", 73005, "mgr")
        check("3g", "cancel PENDING -> CANCELLED, reserved unchanged", r[0] == "ok" and D(73005) == "CANCELLED" and B(53005)[1] == 0, r)
        pending(73006, 53005, 3); approve(73006)
        r = call("sp_cancel_donation", 73006, "mgr")
        check("3h", "cancel OFFERED releases reservation", r[0] == "ok" and D(73006) == "CANCELLED" and B(53005) == (10, 0, "ACTIVE"), (r, B(53005)))
        pending(73007, 53005, 4); approve(73007); accept(73007)
        r = call("sp_cancel_donation", 73007, "mgr")
        check("3i", "cancel ACCEPTED releases reservation", r[0] == "ok" and D(73007) == "CANCELLED" and B(53005) == (10, 0, "ACTIVE"), (r, B(53005)))

        # ---- 4. reserved stock excluded from sales and markdowns
        print("\n== 4. Reserved stock")
        batch(54001, 902, 10, expiry=3); batch(54002, 902, 10, expiry=6)
        pending(74001, 54001, 10); approve(74001)
        r = call("sp_place_sale", 902, 5, "IN_STORE")
        lines = q("SELECT batch_id, qty FROM sale WHERE sale_id = %s", r[1][0][0]) if r[0] == "ok" else None
        check("4a", "FEFO sale skips fully reserved earliest batch", lines == ((54002, 5),) and B(54001) == (10, 10, "ACTIVE"), (r, lines))
        r = call("sp_place_sale", 902, 6, "IN_STORE")
        check("4b", "sale larger than unreserved stock fails", r[0] == "err" and B(54002)[0] == 5, r)
        q("UPDATE inventory_batch SET expiry_date = DATE_ADD(CURDATE(), INTERVAL 1 DAY) WHERE batch_id = 54001")
        batch(54003, 902, 10, expiry=1)
        r = call("sp_apply_markdowns")
        price = lambda bid: float(q("SELECT current_price FROM inventory_batch WHERE batch_id=%s", bid)[0][0])  # noqa: E731
        check("4c", "markdown skips reserved batch, marks down unreserved one",
              r[0] == "ok" and price(54001) == 10.0 and price(54003) == 5.0, (r, price(54001), price(54003)))

        # ---- 5. waste / impact consistency
        print("\n== 5. Waste and impact views")
        batch(55001, 902, 10, expiry=-1, received=-6)
        batch(55002, 902, 10, expiry=-1, received=-6)
        q("UPDATE inventory_batch SET qty_reserved = 10 WHERE batch_id = 55002")
        w = q("SELECT COALESCE(SUM(wasted_quantity),0), COUNT(*) FROM v_waste")[0]
        imp = q("SELECT total_units_donated, completed_donations, total_expired_units, expired_batches FROM v_impact")[0]
        check("5a", "v_impact expired units/batches == v_waste totals", (int(imp[2]), imp[3]) == (int(w[0]), w[1]), (w, imp))
        row = q("SELECT wasted_quantity, estimated_waste_cost FROM v_waste WHERE batch_id = 55001")
        check("5b", "expired unreserved batch: waste 10, cost 10 x unit_cost", row == ((10, 60),) or
              (row and row[0][0] == 10 and float(row[0][1]) == 60.0), row)
        check("5c", "fully reserved expired batch excluded (no zero rows)",
              q("SELECT COUNT(*) FROM v_waste WHERE batch_id = 55002 OR wasted_quantity <= 0")[0][0] == 0)
        check("5d", "impact counts picked-up units (10 + 10 from test 3)", (int(imp[0]), imp[1]) == (20, 2), imp)

        # ---- 6. daily event
        print("\n== 6. ev_daily_expiry_check (one-shot run in scratch DB)")
        batch(56001, 901, 10, expiry=3, received=-6); pending(76001, 56001, 4); approve(76001)
        q("UPDATE inventory_batch SET expiry_date = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE batch_id = 56001")
        q("UPDATE donation SET pickup_by = DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE donation_id = 76001")
        q("ALTER EVENT ev_daily_expiry_check ON SCHEDULE AT CURRENT_TIMESTAMP + INTERVAL 2 SECOND "
          "ON COMPLETION PRESERVE ENABLE")
        for _ in range(30):
            time.sleep(1)
            if B(56001)[2] == "EXPIRED":
                break
        check("6a", "event expired donation, released reservation, then marked batch EXPIRED",
              D(76001) == "EXPIRED" and B(56001) == (10, 0, "EXPIRED"), (D(76001), B(56001)))
        q("ALTER EVENT ev_daily_expiry_check ON SCHEDULE EVERY 1 DAY "
          "STARTS (CURRENT_DATE + INTERVAL 1 DAY) ON COMPLETION NOT PRESERVE DISABLE")
    finally:
        db.conn.close()

    print(f"\nRESULT: {sum(results)}/{len(results)} checks passed")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: test_phase2a.py <scratch database name, e.g. restocker_test_2a2>")
    try:
        sys.exit(main(sys.argv[1]))
    except SafetyStop as stop:
        print("STOP:", stop)
        sys.exit(2)
