"""Add clearly labelled current-date demo batches to a demo database (idempotent).

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/seed_demo_scenarios.py [--target restocker_demo] [--dry-run]

Why: the synthetic history ends 2026-10-31, so on a later demo date no stock is near expiry.
This script RECEIVES a few new batches dated relative to today (CURDATE()); it never
updates or deletes any existing row and never shifts historical timestamps.

Each batch is inserted exactly like POST /api/batches does it (status ACTIVE,
qty_remaining = qty_received, nothing reserved, original_price = current_price =
product.base_price; received_date <= today <= expiry_date). risk_score is the
OPERATIONAL heuristic input chosen per scenario (documented below); it is not an ML
prediction. No donation, sale, markdown or reservation is created here: those happen only
through the existing procedures (POST /api/donations/match, /markdowns/run, ...).

Every generated batch is recorded in the table demo_scenario_batch (scenario_key primary
key -> batch_id). Re-running skips scenarios that already exist. Only restocker_demo and
restocker_test_demo_* databases that contain demo_provenance are accepted.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_demo_db import TARGET_RE, Stop, connect, q  # noqa: E402

SCRIPT_VERSION = "demo-scenarios-1.0.0"
# key, product_id, qty, received offset (days), expiry offset (days), operational risk_score, purpose / rule exercised
SCENARIOS = [
    ("expiring_1d_markdown", 1, 18, -6, 1, 0.65,
     "Milk expiring tomorrow: sp_apply_markdowns tier <=1 day & risk>=0.60 -> 50% of original_price"),
    ("expiring_2d_markdown", 5, 25, -2, 2, 0.55,
     "Bread expiring in 2 days: markdown tier <=2 days & risk>=0.50 -> 65% of original_price"),
    ("expiring_7d", 2, 30, -1, 6, 0.20,
     "Curd expiring in 6 days: listed by /api/reports/expiring-soon; no markdown (>3 days), not donation-eligible (risk<0.70)"),
    ("healthy_stock", 19, 40, -5, 85, 0.05,
     "Frozen peas with 85 days left: healthy, sellable stock (no markdown, not expiring)"),
    ("low_stock", 4, 5, -1, 6, 0.10,
     "Butter: only 5 available vs reorder_level 12 -> /api/reports/low-stock shows a positive but insufficient stock"),
    ("donation_accept", 7, 20, 0, 4, 0.82,
     "Rusk 200g, 4 days left, risk 0.82: eligible for sp_match_donations (>=2 days, risk>=0.70); "
     "Bakery -> NGO 6 (highest-capacity verified NGO accepting Bakery)"),
    ("donation_reject", 6, 15, 0, 4, 0.78,
     "Burger buns, 4 days left, risk 0.78: second eligible Bakery batch (for the NGO reject flow)"),
]


def seed(target, dry_run=False, log=print):
    if not TARGET_RE.fullmatch(target):
        raise Stop(f"refusing {target!r}: only restocker_demo or restocker_test_demo_*")
    conn = connect()
    cur = conn.cursor()
    try:
        if not q(cur, "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='demo_provenance'", target):
            raise Stop(f"{target} is not a completed demo build (no demo_provenance)")
        q(cur, f"USE `{target}`")
        q(cur, """CREATE TABLE IF NOT EXISTS demo_scenario_batch (
                    scenario_key VARCHAR(40) PRIMARY KEY,
                    batch_id INT NOT NULL UNIQUE,
                    description VARCHAR(255) NOT NULL,
                    script_version VARCHAR(32) NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CONSTRAINT fk_demo_scenario_batch FOREIGN KEY (batch_id) REFERENCES inventory_batch(batch_id)
                  ) COMMENT='Current-date demo batches added by demo/seed_demo_scenarios.py (synthetic, labelled)'""")
        existing = dict(q(cur, "SELECT scenario_key, batch_id FROM demo_scenario_batch"))
        created, skipped = [], []
        conn.begin()
        for key, pid, qty, rec, exp, risk, desc in SCENARIOS:
            if key in existing:
                skipped.append((key, existing[key]))
                continue
            product = q(cur, """SELECT p.base_price, c.is_perishable FROM product p JOIN category c USING (category_id)
                                WHERE p.product_id = %s""", pid)
            if not product:
                raise Stop(f"product {pid} does not exist")
            if dry_run:
                created.append((key, None))
                continue
            q(cur, """INSERT INTO inventory_batch (product_id, qty_received, qty_remaining, received_date, expiry_date,
                                                 current_price, original_price, risk_score, status, qty_reserved)
                      VALUES (%s, %s, %s, DATE_ADD(CURDATE(), INTERVAL %s DAY), DATE_ADD(CURDATE(), INTERVAL %s DAY),
                              %s, %s, %s, 'ACTIVE', 0)""", pid, qty, qty, rec, exp, product[0][0], product[0][0], risk)
            batch_id = q(cur, "SELECT LAST_INSERT_ID()")[0][0]
            q(cur, "INSERT INTO demo_scenario_batch (scenario_key, batch_id, description, script_version) VALUES (%s, %s, %s, %s)",
              key, batch_id, desc, SCRIPT_VERSION)
            created.append((key, batch_id))
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
        return created, skipped
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Add current-date demo scenario batches (idempotent)")
    p.add_argument("--target", default="restocker_demo")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    try:
        created, skipped = seed(a.target, a.dry_run)
    except Stop as stop:
        print(f"REFUSED: {stop}")
        sys.exit(2)
    for key, bid in created:
        print(f"{'would create' if a.dry_run else 'created'} {key:<22} batch_id={bid}")
    for key, bid in skipped:
        print(f"exists  {key:<22} batch_id={bid} (unchanged)")
    print(f"{a.target}: {len(created)} created, {len(skipped)} already present")


if __name__ == "__main__":
    main()
