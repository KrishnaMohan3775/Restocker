"""Phase 5.5 matching equivalence, directly against three identically built demo clones (SQL only).

    OLD   : seeded clone WITHOUT the Phase 5.5 migration  (original sp_match_donations)
    NEW_A : seeded clone WITH the migration               (single-batch path)
    NEW_B : seeded clone WITH the migration               (store-wide path, refactored)

Prepare (repository root, backend virtualenv), for each of the three names:
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py --target <name>
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py --target <name>
and for NEW_A and NEW_B only:
    backend/.venv/Scripts/python.exe -I demo/apply_phase5_5.py --target <name>
Run:
    MATCH_OLD_DB=<old> MATCH_NEW_A_DB=<a> MATCH_NEW_B_DB=<b> backend/.venv/Scripts/python.exe -I tests/demo/test_batch_match.py

The same extra competing batches are inserted into all three clones (fixture on isolated clones).
Checks: (1) refactored store-wide matching == original store-wide matching; (2) matching every
eligible batch one at a time in store-wide order == store-wide matching; (3) the rule set excludes
batches below risk 0.70 and nothing changes risk_score; (4) one MATCHED event per created donation.
"""
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "demo"))
import build_demo_db  # noqa: E402

OLD, NEW_A, NEW_B = (os.environ.get(k, "") for k in ("MATCH_OLD_DB", "MATCH_NEW_A_DB", "MATCH_NEW_B_DB"))
if not all(n.startswith("restocker_test_demo_") for n in (OLD, NEW_A, NEW_B)) or len({OLD, NEW_A, NEW_B}) != 3:
    sys.exit("set MATCH_OLD_DB / MATCH_NEW_A_DB / MATCH_NEW_B_DB to three distinct restocker_test_demo_* clones")

CONN = build_demo_db.connect()
CUR = CONN.cursor()
S = {}

# product_id, qty, expiry offset (days), risk_score — competing for the same NGOs and pickup dates.
EXTRA = [(7, 60, 3, 0.91), (6, 40, 3, 0.88), (5, 35, 3, 0.75), (7, 25, 4, 0.70), (6, 30, 5, 0.95),
         (1, 50, 3, 0.80), (2, 45, 4, 0.72), (19, 20, 6, 0.99), (5, 15, 2, 0.85), (7, 10, 3, 0.69),
         (6, 12, 1, 0.95), (2, 22, 9, 0.30)]


def sql(db, query, *args):
    CUR.execute(f"USE `{db}`")
    CUR.execute(query, args or None)
    return CUR.fetchall() if CUR.description else CUR.rowcount


def call(db, proc, *args):
    CUR.execute(f"USE `{db}`")
    CUR.execute(f"CALL {proc}({', '.join(['%s'] * len(args))})", args or None)
    rows = CUR.fetchall() if CUR.description else ()
    while CUR.nextset():
        pass
    return rows


def donations(db, after_id):
    return sql(db, "SELECT batch_id, ngo_id, qty, status, pickup_by, offer_unit_price FROM donation "
                   "WHERE donation_id > %s ORDER BY donation_id", after_id)


def setUpModule():
    for db in (OLD, NEW_A, NEW_B):
        sql(db, "SELECT 1")
    assert not sql(OLD, "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='workflow_event'", OLD), \
        "OLD must not have the Phase 5.5 migration"
    for db in (NEW_A, NEW_B):
        assert sql(db, "SELECT 1 FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s AND ROUTINE_NAME='sp_match_donations_for'", db), \
            f"{db} must have the Phase 5.5 migration"
    S["start"] = {}
    for db in (OLD, NEW_A, NEW_B):
        S["start"][db] = sql(db, "SELECT COALESCE(MAX(donation_id), 0) FROM donation")[0][0]
        for product, qty, days, risk in EXTRA:
            sql(db, "INSERT INTO inventory_batch (product_id, qty_received, qty_remaining, received_date, expiry_date, "
                    "current_price, original_price, risk_score, status, qty_reserved) "
                    "SELECT %s, %s, %s, CURDATE(), DATE_ADD(CURDATE(), INTERVAL %s DAY), base_price, base_price, %s, 'ACTIVE', 0 "
                    "FROM product WHERE product_id = %s", product, qty, qty, days, risk, product)
        CONN.commit()
    # Identical starting states (same ids, same rows) across the three clones.
    S["fixture"] = {db: sql(db, "SELECT batch_id, product_id, qty_remaining, qty_reserved, expiry_date, risk_score, status "
                               "FROM inventory_batch WHERE batch_id > 3388 ORDER BY batch_id") for db in (OLD, NEW_A, NEW_B)}
    S["risk_before"] = sql(NEW_A, "SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id")


class A_Equivalence(unittest.TestCase):
    def test_0_identical_fixtures(self):
        self.assertEqual(S["fixture"][OLD], S["fixture"][NEW_A])
        self.assertEqual(S["fixture"][OLD], S["fixture"][NEW_B])

    def test_1_storewide_unchanged_by_refactor(self):
        n_old = call(OLD, "sp_match_donations")[0][0]
        n_new = call(NEW_B, "sp_match_donations")[0][0]
        self.assertGreaterEqual(n_old, 5, "the fixture should produce several competing matches")
        self.assertEqual(n_old, n_new)
        self.assertEqual(donations(OLD, S["start"][OLD]), donations(NEW_B, S["start"][NEW_B]))

    def test_2_single_batch_path_equals_storewide(self):
        order = [r[0] for r in sql(NEW_A, "SELECT batch_id FROM v_donation_batch_eligibility WHERE eligible = 1 "
                                          "ORDER BY expiry_date, risk_score DESC, batch_id")]
        self.assertTrue(order)
        total = 0
        for batch_id in order:
            total += call(NEW_A, "sp_match_donations_for", batch_id)[0][0]
        storewide = donations(NEW_B, S["start"][NEW_B])
        self.assertEqual(total, len(storewide))
        self.assertEqual(donations(NEW_A, S["start"][NEW_A]), storewide)

    def test_3_rules_hold_and_risk_untouched(self):
        made = donations(NEW_A, S["start"][NEW_A])
        risks = dict(sql(NEW_A, "SELECT batch_id, risk_score FROM inventory_batch"))
        self.assertTrue(all(float(risks[b]) >= 0.70 for b, *_ in made))            # nothing below the threshold matched
        low = [r[0] for r in sql(NEW_A, "SELECT batch_id FROM inventory_batch WHERE risk_score < 0.70 AND status IN ('ACTIVE','LOW_STOCK') "
                                        "AND expiry_date >= DATE_ADD(CURDATE(), INTERVAL 2 DAY) AND qty_remaining > qty_reserved")]
        self.assertTrue(low)
        for b in low:                                                                 # single-batch call on an ineligible batch
            self.assertEqual(call(NEW_A, "sp_match_donations_for", b)[0][0], 0)
        self.assertEqual(sql(NEW_A, "SELECT batch_id, risk_score FROM inventory_batch ORDER BY batch_id"), S["risk_before"])
        flags = sql(NEW_A, "SELECT risk_ok, expiry_ok, eligible FROM v_donation_batch_eligibility WHERE batch_id = %s", low[0])[0]
        self.assertEqual((flags[0], flags[2]), (0, 0))

    def test_4_one_matched_event_per_donation(self):
        for db in (NEW_A, NEW_B):
            ids = [r[0] for r in sql(db, "SELECT donation_id FROM donation WHERE donation_id > %s", S["start"][db])]
            ev = sql(db, "SELECT donation_id, action, from_status, to_status, actor_role FROM workflow_event "
                         "WHERE entity_type='DONATION' AND donation_id > %s ORDER BY event_id", S["start"][db])
            self.assertEqual([e[0] for e in ev], ids)
            self.assertTrue(all(e[1:] == ("DONATION_MATCHED", None, "PENDING_APPROVAL", "SYSTEM") for e in ev))
        with self.assertRaises(Exception) as ctx:                                     # append-only
            sql(NEW_A, "UPDATE workflow_event SET detail = 'x' LIMIT 1")
        self.assertIn("append-only", str(ctx.exception))
        with self.assertRaises(Exception):
            sql(NEW_A, "DELETE FROM workflow_event LIMIT 1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
