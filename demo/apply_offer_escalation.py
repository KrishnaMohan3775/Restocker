"""Apply the Phase 8 donation offer-round migration to a DEMO database (idempotent, target-verified).

Installs, in order:
  1. the donation columns / constraints and the 50% backfill
     (db/migrations/phase8_001_donation_offer_rounds.sql) - only if the columns are missing
  2. sp_escalate_donation_offer (the one definition in db/procedures.sql)
  3. the offer-terms triggers and the escalation-aware trg_donation_event_insert (same migration file)

Requires the Phase 5.5 migration (demo/apply_phase5_5.py) on the target. Targets: restocker_demo or
restocker_test_demo_* built by demo/build_demo_db.py (demo_provenance is checked). Refuses everything
else, including the live `restocker` and every synthetic database.

Usage:
  python -I demo/apply_offer_escalation.py --target restocker_test_demo_x [--dry-run] [--reapply]
Without --reapply an already fully applied target is reported and left unchanged. --reapply never
re-runs the ALTER or the backfill; it only recreates the procedure and triggers.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from apply_phase5_5 import code_lines, split_sql, state as phase5_5_state, verify_target  # noqa: E402
from build_demo_db import Stop, connect, q  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MIGRATION = REPO / "db" / "migrations" / "phase8_001_donation_offer_rounds.sql"
PROCEDURES = REPO / "db" / "procedures.sql"
COLUMNS = ("offer_original_price", "offer_discount_percent", "offer_round", "previous_donation_id")
TRIGGERS = ("trg_donation_offer_terms_insert", "trg_donation_offer_terms_locked", "trg_donation_event_insert")
PROCEDURE = "sp_escalate_donation_offer"


def load_parts():
    mig = split_sql(MIGRATION.read_text(encoding="utf-8"))
    alter = [s for s in mig if code_lines(s).startswith("ALTER TABLE donation")]
    backfill = [s for s in mig if code_lines(s).startswith("UPDATE donation d")]
    triggers = [s for s in mig if code_lines(s).startswith(("DROP TRIGGER", "CREATE TRIGGER"))]
    procs = [s for s in split_sql(PROCEDURES.read_text(encoding="utf-8"))
             if f"PROCEDURE IF EXISTS {PROCEDURE}" in s or f"CREATE PROCEDURE `{PROCEDURE}`" in s]
    if len(alter) != 1 or len(backfill) != 1 or len(triggers) != 2 * len(TRIGGERS) or len(procs) != 2:
        raise Stop(f"unexpected migration sources (alter {len(alter)}, backfill {len(backfill)}, "
                   f"triggers {len(triggers)}, procedure {len(procs)})")
    return alter, backfill, procs, triggers


def state(cur, target):
    one = lambda sql, *a: q(cur, sql, *a)[0][0]  # noqa: E731
    return {
        "columns": one("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME='donation' "
                       "AND COLUMN_NAME IN (%s, %s, %s, %s)", target, *COLUMNS) == len(COLUMNS),
        "procedure": one("SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s AND ROUTINE_NAME=%s",
                         target, PROCEDURE) == 1,
        "triggers": one("SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s AND TRIGGER_NAME IN (%s, %s) ",
                        target, *TRIGGERS[:2]) == 2
                    and one("SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s "
                            "AND TRIGGER_NAME='trg_donation_event_insert' AND ACTION_STATEMENT LIKE '%%DONATION_ESCALATED%%'",
                            target) == 1,
    }


def apply(target, dry_run=False, reapply=False, log=print):
    alter, backfill, procs, triggers = load_parts()
    conn = connect()
    cur = conn.cursor()
    try:
        verify_target(cur, target)
        prereq = phase5_5_state(cur, target)
        if not all(prereq.values()):
            raise Stop(f"{target}: apply the Phase 5.5 migration first (demo/apply_phase5_5.py); state {prereq}")
        before = state(cur, target)
        if all(before.values()) and not reapply:
            log(f"{target}: Phase 8 offer rounds already applied ({', '.join(before)}); nothing changed")
            return "present", before
        if dry_run:
            log(f"{target}: would apply; current state {before}")
            return "would apply", before
        q(cur, f"USE `{target}`")
        mode = q(cur, "SELECT SQL_MODE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s "
                      "AND ROUTINE_NAME='sp_approve_donation'", target)
        if mode:
            cur.execute("SET SESSION sql_mode = %s", (mode[0][0],))
        if not before["columns"]:
            cur.execute(alter[0])                       # DDL (implicit commit)
            conn.begin()
            backfilled = cur.execute(backfill[0])
            conn.commit()
            log(f"{target}: columns added; {backfilled} existing 50% offers recorded as round 1")
        for stmt in procs + triggers:
            cur.execute(stmt)
        conn.commit()
        after = state(cur, target)
        if not all(after.values()):
            raise Stop(f"{target}: incomplete after applying: {after}")
        log(f"{target}: Phase 8 offer rounds applied (before: {before})")
        return "applied", after
    finally:
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Apply the Phase 8 donation offer-round migration to a demo database")
    p.add_argument("--target", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--reapply", action="store_true", help="recreate the procedure and triggers even if present")
    a = p.parse_args()
    try:
        apply(a.target, a.dry_run, a.reapply)
    except Stop as stop:
        print(f"REFUSED: {stop}")
        sys.exit(2)


if __name__ == "__main__":
    main()
