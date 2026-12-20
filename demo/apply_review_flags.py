"""Apply the Phase 5.3 review-flag migration to a DEMO database (idempotent).

Runs db/migrations/phase5_3_001_batch_review_flag.sql (CREATE TABLE IF NOT EXISTS
batch_review_flag) against restocker_demo or a restocker_test_demo_* clone.
Adds one empty table; no existing row or object is changed. Refuses any other
target, including the operational `restocker` database.

Usage:  python -I demo/apply_review_flags.py --target restocker_demo [--dry-run]
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_demo_db import TARGET_RE, Stop, connect, q  # noqa: E402

MIGRATION = Path(__file__).resolve().parent.parent / "db" / "migrations" / "phase5_3_001_batch_review_flag.sql"
TABLE = "batch_review_flag"


def migration_sql():
    text = MIGRATION.read_text(encoding="utf-8")
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    statements = [s.strip() for s in body.split(";") if s.strip()]
    if len(statements) != 1 or not re.match(r"CREATE TABLE IF NOT EXISTS\s+batch_review_flag\b", statements[0]):
        raise Stop(f"unexpected migration content in {MIGRATION.name}")
    return statements[0]


def apply(target, dry_run=False):
    if not TARGET_RE.fullmatch(target):
        raise Stop(f"refusing {target!r}: only restocker_demo or restocker_test_demo_*")
    sql = migration_sql()
    conn = connect()
    cur = conn.cursor()
    try:
        if not q(cur, "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='demo_provenance'", target):
            raise Stop(f"{target} is not a completed demo build (no demo_provenance)")
        exists = bool(q(cur, "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s", target, TABLE))
        if exists or dry_run:
            return "present" if exists else "would create"
        q(cur, f"USE `{target}`")
        q(cur, sql)
        conn.commit()
        return "created"
    finally:
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Create batch_review_flag in a demo database (idempotent)")
    p.add_argument("--target", default="restocker_demo")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    try:
        outcome = apply(a.target, a.dry_run)
    except Stop as stop:
        print(f"REFUSED: {stop}")
        sys.exit(2)
    print(f"{a.target}: {TABLE} {outcome}")


if __name__ == "__main__":
    main()
