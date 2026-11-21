"""Validation checks for a generated synthetic database.

Usage (repository root):
    backend/.venv/Scripts/python.exe -I synthetic/validate.py [--database restocker_synthetic]

Each check is an SQL query (or a Python function) returning the number of
violations: 0 = PASS, > 0 = FAIL, None = SKIPPED (the dataset predates the
feature, e.g. checks 26-27 on generator < 1.2.0 databases).
Each check is labelled "invariant" (independent rule checked from raw
records) or "consistency" (re-derives a generator formula, mirrors a CHECK
constraint, or uses values the generator recorded itself).
Written for generator >= 1.1 databases (restocker_synthetic_v2*).
Reproducibility and re-run idempotence are covered by
tests/synthetic/test_synthetic.py.
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import DEFAULT_DATABASE  # noqa: E402
from db import SynDB  # noqa: E402

ACTIVE = "('OFFERED', 'ACCEPTED')"

CHECKS = [
    ("01 every sale references a valid batch",
     "SELECT COUNT(*) FROM sale s LEFT JOIN inventory_batch b ON b.batch_id = s.batch_id WHERE b.batch_id IS NULL"),
    ("02 every batch references a valid product",
     "SELECT COUNT(*) FROM inventory_batch b LEFT JOIN product p ON p.product_id = b.product_id WHERE p.product_id IS NULL"),
    ("03a no batch sold/donated beyond its stock (received - remaining = sold + picked up)",
     """SELECT COUNT(*) FROM inventory_batch b
        LEFT JOIN (SELECT batch_id, SUM(qty) q FROM sale GROUP BY batch_id) s ON s.batch_id = b.batch_id
        LEFT JOIN (SELECT batch_id, SUM(picked_up_qty) q FROM donation WHERE status='PICKED_UP' GROUP BY batch_id) d
               ON d.batch_id = b.batch_id
        WHERE b.qty_received - b.qty_remaining <> COALESCE(s.q, 0) + COALESCE(d.q, 0)"""),
    ("03b daily fulfilled sales <= latent demand and <= stock available at open",
     "SELECT COUNT(*) FROM synthetic_daily_demand WHERE fulfilled_qty > latent_demand OR fulfilled_qty > available_at_open"),
    ("03c daily fulfilled quantity equals recorded sale lines",
     """SELECT COUNT(*) FROM synthetic_daily_demand dd
        LEFT JOIN (SELECT b.product_id, DATE(s.sale_date) d, SUM(s.qty) q FROM sale s
                   JOIN inventory_batch b ON b.batch_id = s.batch_id GROUP BY 1, 2) x
               ON x.product_id = dd.product_id AND x.d = dd.sim_date
        WHERE dd.fulfilled_qty <> COALESCE(x.q, 0)"""),
    ("03d stockout flag set exactly when demand was unmet",
     "SELECT COUNT(*) FROM synthetic_daily_demand WHERE stockout <> (unmet_demand > 0)"),
    ("04 no negative or impossible remaining / reserved quantities",
     """SELECT COUNT(*) FROM inventory_batch WHERE qty_remaining < 0 OR qty_reserved < 0
        OR qty_reserved > qty_remaining OR qty_remaining > qty_received"""),
    ("05a outcomes reconcile: received = sold + donated + expired unsold + remaining at end",
     """SELECT COUNT(*) FROM synthetic_batch_outcome
        WHERE qty_received <> qty_sold + qty_donated + qty_expired_unsold + qty_remaining_end"""),
    ("05b outcome quantities match transactions and batch state",
     """SELECT COUNT(*) FROM synthetic_batch_outcome o JOIN inventory_batch b ON b.batch_id = o.batch_id
        LEFT JOIN (SELECT batch_id, SUM(qty) q FROM sale GROUP BY batch_id) s ON s.batch_id = o.batch_id
        LEFT JOIN (SELECT batch_id, SUM(picked_up_qty) q FROM donation WHERE status='PICKED_UP' GROUP BY batch_id) d
               ON d.batch_id = o.batch_id
        WHERE o.qty_sold <> COALESCE(s.q, 0) OR o.qty_donated <> COALESCE(d.q, 0)
           OR o.qty_expired_unsold + o.qty_remaining_end <> b.qty_remaining OR o.qty_reserved_end <> b.qty_reserved"""),
    ("05c every batch has exactly one outcome",
     "SELECT (SELECT COUNT(*) FROM inventory_batch) - (SELECT COUNT(*) FROM synthetic_batch_outcome)"),
    ("06 no sale before receipt or after expiry",
     """SELECT COUNT(*) FROM sale s JOIN inventory_batch b ON b.batch_id = s.batch_id
        WHERE DATE(s.sale_date) < b.received_date
           OR (b.expiry_date IS NOT NULL AND DATE(s.sale_date) > b.expiry_date)"""),
    ("07a donation fields consistent with lifecycle status",
     """SELECT COUNT(*) FROM donation WHERE
        (status = 'PENDING_APPROVAL' AND (approved_at IS NOT NULL OR offered_at IS NOT NULL))
     OR (status IN ('OFFERED','ACCEPTED','REJECTED','PICKED_UP') AND (approved_by IS NULL OR approved_at IS NULL OR offered_at IS NULL))
     OR (status IN ('ACCEPTED','REJECTED','PICKED_UP') AND responded_at IS NULL)
     OR (status = 'PICKED_UP' AND (picked_up_at IS NULL OR picked_up_qty <> qty))
     OR (status <> 'PICKED_UP' AND (picked_up_qty <> 0 OR picked_up_at IS NOT NULL))
     OR (status = 'REJECTED' AND rejection_reason IS NULL)
     OR (status = 'CANCELLED' AND (cancelled_at IS NULL OR cancelled_by IS NULL))
     OR (status <> 'CANCELLED' AND cancelled_at IS NOT NULL)"""),
    ("07b donation timestamps in lifecycle order; pickup by deadline",
     """SELECT COUNT(*) FROM donation WHERE
        (responded_at IS NOT NULL AND responded_at < offered_at)
     OR (picked_up_at IS NOT NULL AND (picked_up_at < responded_at OR DATE(picked_up_at) > pickup_by))
     OR (status = 'EXPIRED' AND pickup_by >= (SELECT end_date FROM synthetic_generation_meta WHERE meta_id = 1))"""),
    ("07c donations only for perishable, expiring batches before their expiry",
     """SELECT COUNT(*) FROM donation d JOIN inventory_batch b ON b.batch_id = d.batch_id
        WHERE b.expiry_date IS NULL OR d.pickup_by > b.expiry_date"""),
    ("08 NGO daily capacity (kg) not exceeded by picked-up donations",
     """SELECT COUNT(*) FROM (SELECT d.ngo_id, d.pickup_by, SUM(d.picked_up_qty * p.unit_weight_kg) kg
        FROM donation d JOIN inventory_batch b ON b.batch_id = d.batch_id JOIN product p ON p.product_id = b.product_id
        WHERE d.status = 'PICKED_UP' GROUP BY d.ngo_id, d.pickup_by) x
        JOIN ngo n ON n.ngo_id = x.ngo_id WHERE x.kg > n.capacity_kg_per_day"""),
    ("08b donations only to verified NGOs accepting the category",
     """SELECT COUNT(*) FROM donation d JOIN ngo n ON n.ngo_id = d.ngo_id
        JOIN inventory_batch b ON b.batch_id = d.batch_id JOIN product p ON p.product_id = b.product_id
        JOIN category c ON c.category_id = p.category_id
        WHERE n.is_verified = 0 OR (n.accepts_categories IS NOT NULL
              AND NOT JSON_CONTAINS(n.accepts_categories, JSON_QUOTE(c.name)))"""),
    ("09a reserved stock equals open OFFERED/ACCEPTED donation quantities",
     f"""SELECT COUNT(*) FROM inventory_batch b
        LEFT JOIN (SELECT batch_id, SUM(qty) q FROM donation WHERE status IN {ACTIVE} GROUP BY batch_id) d
               ON d.batch_id = b.batch_id
        WHERE b.qty_reserved <> COALESCE(d.q, 0)"""),
    ("09b donation quantities within the batch's unsold stock",
     """SELECT COUNT(*) FROM donation d JOIN inventory_batch b ON b.batch_id = d.batch_id
        LEFT JOIN (SELECT batch_id, SUM(qty) q FROM sale GROUP BY batch_id) s ON s.batch_id = d.batch_id
        WHERE d.qty > b.qty_received OR d.picked_up_qty > b.qty_received - COALESCE(s.q, 0)"""),
    ("10a price-change chain: first old price = original, each old = previous new",
     """SELECT COUNT(*) FROM (
          SELECT pc.batch_id, pc.old_price, b.original_price,
                 LAG(pc.new_price) OVER (PARTITION BY pc.batch_id ORDER BY pc.changed_at, pc.change_id) prev_new
          FROM price_change pc JOIN inventory_batch b ON b.batch_id = pc.batch_id) x
        WHERE (x.prev_new IS NULL AND x.old_price <> x.original_price)
           OR (x.prev_new IS NOT NULL AND x.old_price <> x.prev_new)"""),
    ("10b current price = last logged price (or original price if never changed)",
     """SELECT COUNT(*) FROM inventory_batch b
        LEFT JOIN (SELECT batch_id, new_price, ROW_NUMBER() OVER (PARTITION BY batch_id
                   ORDER BY changed_at DESC, change_id DESC) rn FROM price_change) pc
               ON pc.batch_id = b.batch_id AND pc.rn = 1
        WHERE b.current_price <> COALESCE(pc.new_price, b.original_price)"""),
    ("10c markdowns never compound below 50% of original price",
     "SELECT COUNT(*) FROM inventory_batch WHERE current_price < ROUND(original_price * 0.50, 2)"),
    ("11 no test/demo records; NGOs all synthetic; catalogue products only",
     """SELECT (SELECT COUNT(*) FROM product WHERE product_id NOT BETWEEN 1 AND 30
                OR name LIKE '%[TEST]%' OR name LIKE '%[DEMO]%')
             + (SELECT COUNT(*) FROM ngo WHERE name NOT LIKE '[SYNTHETIC]%')"""),
    ("12 operational database unchanged during generation (fingerprint before = after)",
     """SELECT COUNT(*) FROM synthetic_generation_meta
        WHERE operational_fingerprint_before IS NULL
           OR NOT (operational_fingerprint_before <=> operational_fingerprint_after)"""),
    ("13 expired batches processed; sold-out batches depleted (status consistency)",
     """SELECT COUNT(*) FROM inventory_batch b JOIN synthetic_generation_meta m ON m.meta_id = 1
        WHERE (b.expiry_date < m.end_date AND b.qty_remaining > 0 AND b.status <> 'EXPIRED')
           OR (b.qty_remaining = 0 AND b.status NOT IN ('DEPLETED')
               AND b.received_date < m.end_date)"""),
    ("14 one daily-demand row per simulated product and day",
     """SELECT COUNT(*) FROM (SELECT product_id, COUNT(*) n FROM synthetic_daily_demand GROUP BY product_id) x
        JOIN synthetic_generation_meta m ON m.meta_id = 1 WHERE x.n <> m.days"""),
    ("15 real-time daily event disabled in the synthetic database",
     "SELECT COUNT(*) FROM information_schema.EVENTS WHERE EVENT_SCHEMA = DATABASE() AND STATUS <> 'DISABLED'"),
    ("16 outcome targets: not-sold = received - sold; waste = expired unsold; labels only on final perishables",
     """SELECT COUNT(*) FROM synthetic_batch_outcome WHERE
        qty_not_sold <> qty_received - qty_sold
     OR (is_final = 1 AND (qty_remaining_end <> 0 OR qty_reserved_end <> 0))
     OR (is_final = 0 AND qty_expired_unsold <> 0)
     OR ((is_final = 1 AND is_perishable = 1) <> (unsold_risk_label IS NOT NULL))
     OR ((unsold_risk_label IS NULL) <> (waste_label IS NULL))
     OR (unsold_risk_label IS NOT NULL AND (unsold_qty <> qty_not_sold
         OR unsold_risk_label <> (qty_not_sold > 0) OR waste_label <> (qty_expired_unsold > 0)
         OR unsold_fraction <> ROUND(qty_not_sold / qty_received, 4)
         OR waste_fraction <> ROUND(qty_expired_unsold / qty_received, 4)))"""),
    ("17 snapshot sold/donated-to-date equal timestamped events before snapshot_at",
     """SELECT COUNT(*) FROM synthetic_batch_daily_snapshot s
        WHERE s.qty_sold_to_date <> (SELECT COALESCE(SUM(x.qty), 0) FROM sale x
                                     WHERE x.batch_id = s.batch_id AND x.sale_date < s.snapshot_at)
           OR s.qty_donated_to_date <> (SELECT COALESCE(SUM(d.picked_up_qty), 0) FROM donation d
                                        WHERE d.batch_id = s.batch_id AND d.status = 'PICKED_UP'
                                          AND d.picked_up_at < s.snapshot_at)"""),
    ("18 snapshot reservations equal donations active at snapshot_at (rebuilt from timestamps)",
     """SELECT COUNT(*) FROM synthetic_batch_daily_snapshot s
        WHERE s.qty_reserved <> (SELECT COALESCE(SUM(d.qty), 0) FROM donation d
              WHERE d.batch_id = s.batch_id AND d.approved_at < s.snapshot_at
                AND (d.picked_up_at IS NULL OR d.picked_up_at > s.snapshot_at)
                AND NOT (d.status = 'REJECTED' AND d.responded_at < s.snapshot_at)
                AND NOT (d.status = 'CANCELLED' AND d.cancelled_at < s.snapshot_at)
                AND NOT (d.status = 'EXPIRED' AND d.pickup_by < DATE(s.snapshot_at)))"""),
    ("19 snapshots timestamped 08:55, cover every batch sold that day, never expired",
     """SELECT (SELECT COUNT(*) FROM sale x LEFT JOIN synthetic_batch_daily_snapshot n
                ON n.batch_id = x.batch_id AND n.snapshot_date = DATE(x.sale_date) WHERE n.batch_id IS NULL)
             + (SELECT COUNT(*) FROM synthetic_batch_daily_snapshot
                WHERE snapshot_at <> TIMESTAMP(snapshot_date, '08:55:00')
                   OR days_to_expiry < 0 OR current_price > original_price OR qty_remaining <= 0
                   OR status NOT IN ('ACTIVE', 'LOW_STOCK'))"""),
    ("20 no open donation past its pickup deadline at the end",
     """SELECT COUNT(*) FROM donation WHERE status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')
        AND pickup_by < (SELECT end_date FROM synthetic_generation_meta WHERE meta_id = 1)"""),
    ("21 offers spread over several NGOs (>= 2 NGOs once >= 10 donations were approved)",
     """SELECT CASE WHEN (SELECT COUNT(*) FROM donation WHERE approved_at IS NOT NULL) >= 10
                     AND (SELECT COUNT(DISTINCT ngo_id) FROM donation WHERE approved_at IS NOT NULL) < 2
                    THEN 1 ELSE 0 END"""),
]

HASH_QUERIES = [
    "SELECT * FROM category ORDER BY category_id",
    "SELECT * FROM supplier ORDER BY supplier_id",
    "SELECT * FROM product ORDER BY product_id",
    "SELECT * FROM ngo ORDER BY ngo_id",
    "SELECT * FROM inventory_batch ORDER BY batch_id",
    "SELECT * FROM price_change ORDER BY change_id",
    "SELECT * FROM donation ORDER BY donation_id",
    # sale_id comes from UUID_SHORT() (server-unique); replace by its rank
    """SELECT s.sale_line_id, DENSE_RANK() OVER (ORDER BY f.first_line) sale_rank, s.batch_id, s.sale_date,
              s.channel, s.qty, s.unit_price, s.discount
       FROM sale s JOIN (SELECT sale_id, MIN(sale_line_id) first_line FROM sale GROUP BY sale_id) f
            ON f.sale_id = s.sale_id ORDER BY s.sale_line_id""",
    "SELECT * FROM synthetic_daily_demand ORDER BY product_id, sim_date",
    "SELECT * FROM synthetic_base_price_history ORDER BY product_id, effective_date",
    "SELECT * FROM synthetic_batch_outcome ORDER BY batch_id",
    "SELECT * FROM synthetic_batch_daily_snapshot ORDER BY snapshot_date, batch_id",
]


def _snapshot_completeness(db):
    """Every batch with stock and not expired at 08:55 of a day has a snapshot that
    day, including days without sales; no snapshot exists outside that window.
    Expected days are rebuilt from receipt, sales and pickups (independent of the
    generator's snapshot query)."""
    end = db.q("SELECT end_date FROM synthetic_generation_meta WHERE meta_id = 1")[0][0]
    sold = {}
    for bid, d, q in db.q("SELECT batch_id, DATE(sale_date), SUM(qty) FROM sale GROUP BY 1, 2"):
        sold.setdefault(bid, {})[d] = int(q)
    picked = {}
    for bid, ts, q in db.q("SELECT batch_id, picked_up_at, picked_up_qty FROM donation WHERE status = 'PICKED_UP'"):
        picked.setdefault(bid, []).append((ts, int(q)))
    actual = {}
    for bid, d in db.q("SELECT batch_id, snapshot_date FROM synthetic_batch_daily_snapshot"):
        actual.setdefault(bid, set()).add(d)
    violations = 0
    for bid, received, expiry, qty in db.q("SELECT batch_id, received_date, expiry_date, qty_received FROM inventory_batch"):
        expected, day, remaining = set(), received, int(qty)
        batch_sold, batch_picked = sold.get(bid, {}), picked.get(bid, [])
        last = min(end, expiry) if expiry is not None else end
        while day <= last:
            at = datetime.combine(day, time(8, 55))
            gone = sum(q for d, q in batch_sold.items() if d < day) + sum(q for ts, q in batch_picked if ts < at)
            if int(qty) - gone <= 0:
                break
            expected.add(day)
            day += timedelta(days=1)
        violations += len(expected ^ actual.get(bid, set()))
    return violations


def _fingerprint_recorded(db):
    cols = {r[0] for r in db.q("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
                                "AND TABLE_NAME = 'synthetic_generation_meta'")}
    if "source_fingerprint" not in cols:
        return None                      # dataset predates provenance (generator < 1.2.0)
    start, end = db.q("SELECT source_fingerprint, source_fingerprint_end FROM synthetic_generation_meta WHERE meta_id = 1")[0]
    return 0 if start and end and start == end and len(start) == 64 else 1


def _risk_timing_documented(db):
    comment = db.q("SELECT COLUMN_COMMENT FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
                   "AND TABLE_NAME = 'synthetic_batch_daily_snapshot' AND COLUMN_NAME = 'risk_score'")
    if not comment or not comment[0][0]:
        return None                      # dataset predates the column comment (generator < 1.2.0)
    return 0 if "07:45" in comment[0][0] else 1


# Reservation active at time T (rebuilt from donation timestamps; EXPIRED releases at 06:00 on pickup_by + 1)
_ACTIVE_AT = """d.approved_at < {t}
                AND (d.picked_up_at IS NULL OR d.picked_up_at > {t})
                AND NOT (d.status = 'REJECTED' AND d.responded_at <= {t})
                AND NOT (d.status = 'CANCELLED' AND d.cancelled_at <= {t})
                AND NOT (d.status = 'EXPIRED' AND TIMESTAMP(d.pickup_by + INTERVAL 1 DAY, '06:00:00') <= {t})"""

CHECKS += [
    ("22 NGO capacity respected at approval time (open approved donations on the same pickup date)",
     f"""SELECT COUNT(*) FROM donation x JOIN ngo n ON n.ngo_id = x.ngo_id
        WHERE x.approved_at IS NOT NULL AND n.capacity_kg_per_day + 0.001 <
              (SELECT SUM(d.qty * p.unit_weight_kg) FROM donation d
               JOIN inventory_batch b ON b.batch_id = d.batch_id JOIN product p ON p.product_id = b.product_id
               WHERE d.ngo_id = x.ngo_id AND d.pickup_by = x.pickup_by
                 AND (d.donation_id = x.donation_id OR ({_ACTIVE_AT.format(t='x.approved_at')})))"""),
    ("23 snapshot completeness: one snapshot per batch per day with stock (incl. days without sales)",
     _snapshot_completeness),
    ("24 no markdown while the batch held an approved donation reservation",
     f"""SELECT COUNT(*) FROM price_change pc WHERE EXISTS (
          SELECT 1 FROM donation d WHERE d.batch_id = pc.batch_id AND {_ACTIVE_AT.format(t='pc.changed_at')})"""),
    ("25 labelled batches still ACTIVE at the end only when they expire on the final day",
     """SELECT COUNT(*) FROM synthetic_batch_outcome o JOIN inventory_batch b ON b.batch_id = o.batch_id
        JOIN synthetic_generation_meta m ON m.meta_id = 1
        WHERE o.unsold_risk_label IS NOT NULL AND b.status = 'ACTIVE' AND NOT (b.expiry_date <=> m.end_date)"""),
    ("26 source fingerprint recorded and unchanged during the run", _fingerprint_recorded),
    ("27 snapshot risk_score column documents its 07:45 calculation time", _risk_timing_documented),
]

# "invariant": independent business/physical rule checked from raw records.
# "consistency": re-derives a generator formula, mirrors a CHECK constraint, or
#                relies on values the generator itself recorded.
CONSISTENCY_CHECKS = {"03b", "03d", "05a", "05b", "05c", "12", "16", "21", "26", "27"}


def check_kind(name):
    return "consistency" if name.split(" ", 1)[0] in CONSISTENCY_CHECKS else "invariant"


def run_checks(db):
    results = []
    for name, check in CHECKS:
        violations = check(db) if callable(check) else int(db.q(check)[0][0])
        status = "SKIPPED" if violations is None else ("PASS" if violations == 0 else "FAIL")
        results.append({"check": name, "kind": check_kind(name), "status": status,
                        "violations": violations, "passed": status != "FAIL"})
    return results


def content_hash(db):
    digest = hashlib.sha256()
    for sql in HASH_QUERIES:
        for row in db.q(sql):
            digest.update(repr(tuple(str(v) for v in row)).encode())
    return digest.hexdigest()


def record_counts(db):
    one = lambda sql: int(db.q(sql)[0][0])  # noqa: E731
    counts = {
        "products": one("SELECT COUNT(DISTINCT product_id) FROM synthetic_daily_demand"),
        "ngos": one("SELECT COUNT(*) FROM ngo"),
        "batches": one("SELECT COUNT(*) FROM inventory_batch"),
        "sale_lines": one("SELECT COUNT(*) FROM sale"),
        "sales": one("SELECT COUNT(DISTINCT sale_id) FROM sale"),
        "units_sold": one("SELECT COALESCE(SUM(qty), 0) FROM sale"),
        "price_changes": one("SELECT COUNT(*) FROM price_change"),
        "list_price_revisions": one("SELECT COUNT(*) FROM synthetic_base_price_history"),
        "donations": one("SELECT COUNT(*) FROM donation"),
        "daily_demand_rows": one("SELECT COUNT(*) FROM synthetic_daily_demand"),
        "stockout_product_days": one("SELECT COUNT(*) FROM synthetic_daily_demand WHERE stockout = 1"),
        "outcomes": one("SELECT COUNT(*) FROM synthetic_batch_outcome"),
        "labelled_perishable_batches": one("SELECT COUNT(*) FROM synthetic_batch_outcome WHERE unsold_risk_label IS NOT NULL"),
        "positive_unsold_labels": one("SELECT COUNT(*) FROM synthetic_batch_outcome WHERE unsold_risk_label = 1"),
        "positive_waste_labels": one("SELECT COUNT(*) FROM synthetic_batch_outcome WHERE waste_label = 1"),
        "batch_snapshots": one("SELECT COUNT(*) FROM synthetic_batch_daily_snapshot"),
        "ngos_offered_donations": one("SELECT COUNT(DISTINCT ngo_id) FROM donation WHERE approved_at IS NOT NULL"),
        "ngos_receiving_pickups": one("SELECT COUNT(DISTINCT ngo_id) FROM donation WHERE status = 'PICKED_UP'"),
        "ngos_matched_any": one("SELECT COUNT(DISTINCT ngo_id) FROM donation"),
    }
    counts["donations_by_status"] = {s: int(n) for s, n in db.q("SELECT status, COUNT(*) FROM donation GROUP BY status ORDER BY status")}
    counts["outcomes_by_type"] = {o: int(n) for o, n in db.q("SELECT outcome, COUNT(*) FROM synthetic_batch_outcome GROUP BY outcome ORDER BY outcome")}
    counts["quantities"] = dict(zip(
        ("received", "sold", "donated", "expired_unsold", "remaining_end", "not_sold"),
        (int(v) for v in db.q("""SELECT SUM(qty_received), SUM(qty_sold), SUM(qty_donated), SUM(qty_expired_unsold),
                                     SUM(qty_remaining_end), SUM(qty_not_sold) FROM synthetic_batch_outcome""")[0])))
    counts["sale_date_range"] = [str(x) for x in db.q("SELECT MIN(DATE(sale_date)), MAX(DATE(sale_date)) FROM sale")[0]]
    return counts


def main():
    parser = argparse.ArgumentParser(description="Validate a RESTOCKER synthetic database")
    parser.add_argument("--database", default=DEFAULT_DATABASE)
    args = parser.parse_args()
    db = SynDB(args.database)
    try:
        if not db.q("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_NAME = 'synthetic_generation_meta'")[0][0]:
            sys.exit(f"{args.database} is not a generator-owned synthetic database")
        results = run_checks(db)
        for r in results:
            print(f"  {r['status']:<7} [{r['kind']:<11}] {r['check']}"
                  + (f"  ({r['violations']} violations)" if r["status"] == "FAIL" else ""))
        print(json.dumps(record_counts(db), indent=1))
        by = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "SKIPPED")}
        kinds = {k: sum(r["kind"] == k for r in results) for k in ("invariant", "consistency")}
        print(f"RESULT: {by['PASS']} passed, {by['FAIL']} failed, {by['SKIPPED']} skipped of {len(results)} "
              f"({kinds['invariant']} invariant, {kinds['consistency']} consistency checks)")
        sys.exit(0 if by["FAIL"] == 0 else 1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
