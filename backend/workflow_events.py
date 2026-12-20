"""Phase 5.5 workflow audit events (table workflow_event; db/migrations/phase5_5_001_workflow_events.sql).

Donation events are written by database triggers inside the procedures' own transactions.
Flag events are written here, through the request's ORM session, so they commit or roll back
together with the flag row they describe. When the migration is absent (the live `restocker`
database, older clones) nothing is written and the existing endpoints behave exactly as before.
"""

from sqlalchemy import text

from db_utils import current_actor, fetch_scalar
from extensions import db

WORKFLOW_TRIGGERS = ("trg_donation_event_insert", "trg_donation_event_update",
                     "trg_workflow_event_no_update", "trg_workflow_event_no_delete")

FLAG_OUTCOMES = ("DONATION_OFFERED", "MARKED_DOWN", "NOT_ELIGIBLE", "NO_ACTION")


def workflow_installed():
    """True when the Phase 5.5 migration is installed: the workflow_event table exists.

    The triggers are deliberately NOT checked here: information_schema.TRIGGERS only shows rows to accounts
    holding the TRIGGER privilege, which the least-privilege application account (SELECT, INSERT, UPDATE,
    EXECUTE) must not have — the check would wrongly report "not installed" in deployment. The migration
    (demo/apply_phase5_5.py) installs table, view, procedures and triggers together and verifies all of them,
    and backend/deploy_check.py verifies the triggers of a deployed database with an admin account."""
    table = fetch_scalar("SELECT COUNT(*) FROM information_schema.TABLES "
                         "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'workflow_event'")
    return bool(table)


def record_flag_event(*, action, flag_id, batch_id, from_status, to_status, detail=None, donation_id=None):
    """Insert a FLAG event in the CURRENT session transaction (caller commits or rolls back)."""
    user_id, email, role = current_actor()
    db.session.execute(text("""
        INSERT INTO workflow_event (entity_type, action, from_status, to_status, batch_id, donation_id,
                                    flag_id, actor_role, actor_user_id, actor_email, detail)
        VALUES ('FLAG', :action, :from_status, :to_status, :batch_id, :donation_id,
                :flag_id, :role, :user_id, :email, :detail)
    """), {"action": action, "from_status": from_status, "to_status": to_status, "batch_id": batch_id,
           "donation_id": donation_id, "flag_id": flag_id, "role": role or "SYSTEM",
           "user_id": user_id, "email": email, "detail": detail})
