"""Apply the Phase 5.5 workflow migration to a DEMO database (idempotent, target-verified).

Installs, in order:
  1. table workflow_event          (db/migrations/phase5_5_001_workflow_events.sql)
  2. view v_donation_batch_eligibility (the one definition in db/views.sql)
  3. db/procedures.sql             (sp_match_donations_for + wrapper, approval risk re-check)
  4. the donation / append-only triggers (same migration file)

Targets: restocker_demo or restocker_test_demo_* built by demo/build_demo_db.py from
restocker_synthetic_v2 (demo_provenance is checked). Refuses everything else, including the
live `restocker` and every synthetic database.

Usage:
  python -I demo/apply_phase5_5.py --target restocker_test_demo_x [--dry-run] [--reapply]
Without --reapply an already fully applied target is reported and left unchanged.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_demo_db import TARGET_RE, Stop, connect, q  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MIGRATION = REPO / "db" / "migrations" / "phase5_5_001_workflow_events.sql"
VIEWS = REPO / "db" / "views.sql"
PROCEDURES = REPO / "db" / "procedures.sql"
TRIGGERS = ("trg_donation_event_insert", "trg_donation_event_update",
            "trg_workflow_event_no_update", "trg_workflow_event_no_delete")
APPROVE_MARKER = "below the donation threshold"


def split_sql(text):
    """Statements of a MySQL script, honouring DELIMITER lines (as tests/database/test_phase2a.py)."""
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


def code_lines(stmt):
    return "\n".join(l for l in stmt.split("\n") if not l.lstrip().startswith("--")).strip()


def load_parts():
    mig = split_sql(MIGRATION.read_text(encoding="utf-8"))
    table = [s for s in mig if code_lines(s).startswith("CREATE TABLE IF NOT EXISTS workflow_event")]
    triggers = [s for s in mig if code_lines(s).startswith(("DROP TRIGGER", "CREATE TRIGGER"))]
    view = [s for s in split_sql(VIEWS.read_text(encoding="utf-8"))
            if "CREATE OR REPLACE VIEW v_donation_batch_eligibility" in s]
    procs = split_sql(PROCEDURES.read_text(encoding="utf-8"))
    if len(table) != 1 or len(triggers) != 2 * len(TRIGGERS) or len(view) != 1:
        raise Stop(f"unexpected migration sources (table {len(table)}, triggers {len(triggers)}, view {len(view)})")
    if not any("CREATE PROCEDURE `sp_match_donations_for`" in s for s in procs) or \
            not any(APPROVE_MARKER in s for s in procs):
        raise Stop("db/procedures.sql does not contain the Phase 5.5 procedures")
    return table, view, procs, triggers


def state(cur, target):
    one = lambda sql, *a: q(cur, sql, *a)[0][0]  # noqa: E731
    return {
        "table": one("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='workflow_event'", target) == 1,
        "view": one("SELECT COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA=%s AND TABLE_NAME='v_donation_batch_eligibility'", target) == 1,
        "match_for": one("SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s AND ROUTINE_NAME='sp_match_donations_for'", target) == 1,
        "approve_recheck": one("SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s AND ROUTINE_NAME='sp_approve_donation' "
                               "AND ROUTINE_DEFINITION LIKE %s", target, f"%{APPROVE_MARKER}%") == 1,
        "triggers": one("SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s AND TRIGGER_NAME IN (%s, %s, %s, %s)",
                        target, *TRIGGERS) == len(TRIGGERS),
    }


def verify_target(cur, target):
    if not TARGET_RE.fullmatch(target) or target == "restocker" or target.startswith("restocker_synthetic"):
        raise Stop(f"refusing {target!r}: only restocker_demo or restocker_test_demo_*")
    rows = q(cur, "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME='demo_provenance'", target)
    if not rows[0][0]:
        raise Stop(f"{target} is not a completed demo build (no demo_provenance)")
    src = q(cur, f"SELECT source_database FROM `{target}`.demo_provenance")
    if len(src) != 1 or src[0][0] != "restocker_synthetic_v2":
        raise Stop(f"{target}: demo_provenance does not record source restocker_synthetic_v2")


def apply(target, dry_run=False, reapply=False, log=print):
    table, view, procs, triggers = load_parts()
    conn = connect()
    cur = conn.cursor()
    try:
        verify_target(cur, target)
        before = state(cur, target)
        if all(before.values()) and not reapply:
            log(f"{target}: Phase 5.5 already applied ({', '.join(before)}); nothing changed")
            return "present", before
        if dry_run:
            log(f"{target}: would apply; current state {before}")
            return "would apply", before
        q(cur, f"USE `{target}`")
        # Recreate the procedures with the sql_mode the database's existing routines were created with.
        mode = q(cur, "SELECT SQL_MODE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s "
                      "AND ROUTINE_NAME='sp_approve_donation'", target)
        if mode:
            cur.execute("SET SESSION sql_mode = %s", (mode[0][0],))
        for stmt in table + view + procs + triggers:
            cur.execute(stmt)
        conn.commit()
        after = state(cur, target)
        if not all(after.values()):
            raise Stop(f"{target}: incomplete after applying: {after}")
        log(f"{target}: Phase 5.5 applied (before: {before})")
        return "applied", after
    finally:
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Apply the Phase 5.5 workflow migration to a demo database")
    p.add_argument("--target", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--reapply", action="store_true", help="re-run even if every part is present")
    a = p.parse_args()
    try:
        apply(a.target, a.dry_run, a.reapply)
    except Stop as stop:
        print(f"REFUSED: {stop}")
        sys.exit(2)


if __name__ == "__main__":
    main()
