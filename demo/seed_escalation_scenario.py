"""Add ONE labelled, current-date batch for the discount-escalation demo (idempotent per day).

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/seed_escalation_scenario.py [--target restocker_demo] [--dry-run]

Why: the demo is presented on a later date than demo/seed_demo_scenarios.py ran, so its donation batches may be
past expiry. This RECEIVES one new batch exactly like POST /api/batches and demo/seed_demo_scenarios.py do
(status ACTIVE, nothing reserved, original_price = current_price = product.base_price), dated relative to today:
Rusk 200g (Bakery -> NGO 6 = ngo@restocker.demo), 20 units, received today, expiring in 5 days, operational
risk_score 0.85 (meets the unchanged donation rules: risk >= 0.70, >= 2 days to expiry). It creates no flag,
donation, price change or reservation; the demo does those through the UI.

Recorded in demo_scenario_batch as discount_escalation_<YYYYMMDD>; a second run on the same day adds nothing.
Only restocker_demo and restocker_test_demo_* databases containing demo_provenance are accepted.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_demo_db import TARGET_RE, Stop, connect, q  # noqa: E402

SCRIPT_VERSION = "demo-escalation-1.0.0"
PRODUCT_ID, QTY, EXPIRY_DAYS, RISK = 7, 20, 5, 0.85


def seed(target, dry_run=False):
    if not TARGET_RE.fullmatch(target):
        raise Stop(f"refusing {target!r}: only restocker_demo or restocker_test_demo_*")
    key = f"discount_escalation_{date.today():%Y%m%d}"
    conn = connect()
    cur = conn.cursor()
    try:
        if not q(cur, "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='demo_provenance'", target):
            raise Stop(f"{target} is not a completed demo build (no demo_provenance)")
        if not q(cur, "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='demo_scenario_batch'", target):
            raise Stop(f"{target} has no demo_scenario_batch table; run demo/seed_demo_scenarios.py first")
        q(cur, f"USE `{target}`")
        existing = q(cur, "SELECT batch_id FROM demo_scenario_batch WHERE scenario_key = %s", key)
        if existing:
            return key, existing[0][0], False
        product = q(cur, "SELECT base_price FROM product WHERE product_id = %s", PRODUCT_ID)
        if not product:
            raise Stop(f"product {PRODUCT_ID} does not exist")
        if dry_run:
            return key, None, True
        conn.begin()
        q(cur, """INSERT INTO inventory_batch (product_id, qty_received, qty_remaining, received_date, expiry_date,
                                             current_price, original_price, risk_score, status, qty_reserved)
                  VALUES (%s, %s, %s, CURDATE(), DATE_ADD(CURDATE(), INTERVAL %s DAY), %s, %s, %s, 'ACTIVE', 0)""",
          PRODUCT_ID, QTY, QTY, EXPIRY_DAYS, product[0][0], product[0][0], RISK)
        batch_id = q(cur, "SELECT LAST_INSERT_ID()")[0][0]
        q(cur, "INSERT INTO demo_scenario_batch (scenario_key, batch_id, description, script_version) VALUES (%s, %s, %s, %s)",
          key, batch_id, "Rusk 200g, 5 days left, risk 0.85: discount escalation demo (50 -> 55 -> 60%), Bakery -> NGO 6",
          SCRIPT_VERSION)
        conn.commit()
        return key, batch_id, True
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Add the current-date discount-escalation demo batch (idempotent per day)")
    p.add_argument("--target", default="restocker_demo")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    try:
        key, batch_id, created = seed(a.target, a.dry_run)
    except Stop as stop:
        print(f"REFUSED: {stop}")
        sys.exit(2)
    state = ("would create" if a.dry_run else "created") if created else "exists (unchanged)"
    print(f"{a.target}: {key} {state} batch_id={batch_id}")


if __name__ == "__main__":
    main()
