"""Staff-to-manager batch review flags (Phase 5.3).

Staff flag a sellable batch for manager attention; a manager resolves the flag.

  (none) --staff flag--> OPEN --manager resolve--> RESOLVED

Rules (enforced here and by the table's constraints):
  * a flag can only be raised on a batch that is ACTIVE or LOW_STOCK, not past
    its expiry date (CURDATE, as in the donation procedures) and with unreserved
    stock left;
  * at most one OPEN flag per batch (unique index uq_flag_open_batch -> 409);
  * reason is one of REASONS; note is required for OTHER;
  * flagged_by / resolved_by always come from the bearer token.

A flag does not change inventory, prices or donations. The response reports, read
only, what has happened to the batch since: price changes logged at or after
flagged_at, and the latest donation recorded for the batch with its status.

Table: db/migrations/phase5_3_001_batch_review_flag.sql. On a database without
it the endpoints answer 503 with an explanation instead of a generic error.
"""

from flask import Blueprint, jsonify
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from auth import MANAGER, STAFF, actor_name, current_user, roles
from db_utils import (
    ApiError,
    body_choice,
    body_int,
    body_str,
    fetch_one,
    fetch_scalar,
    json_body,
    paginate,
    query_choice,
    query_int,
    require_found,
)
from extensions import db
from routes_donations import optional_body
from routes_markdowns import query_bool
from workflow_events import FLAG_OUTCOMES, record_flag_event, workflow_installed

flag_api = Blueprint("flag_api", __name__, url_prefix="/api")

REASONS = ("NEAR_EXPIRY", "SLOW_MOVING", "HIGH_RISK", "OVERSTOCK", "OTHER")
FLAG_STATUSES = ("OPEN", "RESOLVED")
ACTOR_FIELDS = ("flagged_by", "resolved_by", "actor", "user", "user_id", "status")

FLAG_SELECT = """
    SELECT
        f.flag_id,
        f.batch_id,
        b.product_id,
        p.name AS product_name,
        c.name AS category_name,
        f.reason,
        f.note,
        f.status,
        f.flagged_by,
        f.flagged_at,
        CASE WHEN :viewer_role = 'STAFF' AND f.resolved_by IS NOT NULL
             THEN 'Manager' ELSE f.resolved_by END AS resolved_by,
        f.resolved_at,
        f.resolution_note,
        b.status AS batch_status,
        b.expiry_date,
        DATEDIFF(b.expiry_date, CURDATE()) AS days_to_expiry,
        b.qty_remaining,
        b.qty_reserved,
        b.qty_remaining - b.qty_reserved AS qty_available,
        b.current_price,
        b.original_price,
        b.risk_score,
        (SELECT COUNT(*) FROM price_change pc
          WHERE pc.batch_id = f.batch_id AND pc.changed_at >= f.flagged_at) AS price_changes_since_flag,
        d.donation_id AS latest_donation_id,
        d.status AS latest_donation_status,
        d.qty AS latest_donation_qty,
        {resolution}
    FROM batch_review_flag f
    JOIN inventory_batch b ON b.batch_id = f.batch_id
    JOIN product p ON p.product_id = b.product_id
    JOIN category c ON c.category_id = p.category_id
    LEFT JOIN donation d ON d.donation_id = (
        SELECT MAX(d2.donation_id) FROM donation d2 WHERE d2.batch_id = f.batch_id
    )
"""


RESOLUTION_FROM_EVENTS = """(SELECT e.detail FROM workflow_event e WHERE e.flag_id = f.flag_id
          AND e.action = 'FLAG_RESOLVED' ORDER BY e.event_id DESC LIMIT 1) AS resolution_outcome,
        (SELECT e.donation_id FROM workflow_event e WHERE e.flag_id = f.flag_id
          AND e.action = 'FLAG_RESOLVED' ORDER BY e.event_id DESC LIMIT 1) AS resolution_donation_id"""
RESOLUTION_ABSENT = "NULL AS resolution_outcome, NULL AS resolution_donation_id"


def flag_select():
    """FLAG_SELECT with the resolution outcome from workflow events when Phase 5.5 is installed.
    Staff see the role label 'Manager' instead of the resolving manager's e-mail."""
    return FLAG_SELECT.replace("{resolution}", RESOLUTION_FROM_EVENTS if workflow_installed() else RESOLUTION_ABSENT)


def viewer():
    return {"viewer_role": current_user()["role"]}


def require_flag_table():
    present = fetch_scalar("""
        SELECT COUNT(*) FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'batch_review_flag'
    """)
    if not present:
        raise ApiError(503, "Review flags are not installed in this database "
                            "(apply db/migrations/phase5_3_001_batch_review_flag.sql)")


def reject_actor_fields(body):
    supplied = sorted(set(body) & set(ACTOR_FIELDS))
    if supplied:
        raise ApiError(400, f"{', '.join(supplied)} cannot be supplied; the server sets it")
    return body


def optional_text(body, name):
    value = body_str(body, name, required=False, max_length=255)
    value = value.strip() if isinstance(value, str) else None
    return value or None


def flag_row(flag_id):
    return require_found(fetch_one(flag_select() + " WHERE f.flag_id = :flag_id", flag_id=flag_id, **viewer()),
                         f"Flag {flag_id} not found")


@flag_api.get("/flags")
@roles(MANAGER, STAFF)
def list_flags():
    """Filters: status (OPEN|RESOLVED), batch_id, mine=true (flags raised by the caller);
    optional limit/offset. Newest first."""
    require_flag_table()
    where, params = ["1 = 1"], viewer()
    status = query_choice("status", FLAG_STATUSES)
    batch_id = query_int("batch_id", minimum=1)
    mine = query_bool("mine")
    if status is not None:
        where.append("f.status = :status")
        params["status"] = status
    if batch_id is not None:
        where.append("f.batch_id = :batch_id")
        params["batch_id"] = batch_id
    if mine:
        where.append("f.flagged_by = :me")
        params["me"] = actor_name()
    return paginate(flag_select() + " WHERE " + " AND ".join(where), "f.flagged_at DESC, f.flag_id DESC", params)


@flag_api.get("/flags/<int:flag_id>")
@roles(MANAGER, STAFF)
def get_flag(flag_id):
    require_flag_table()
    return jsonify({"data": flag_row(flag_id)})


@flag_api.post("/batches/<int:batch_id>/flags")
@roles(STAFF)
def create_flag(batch_id):
    """Staff flag a batch for manager review. Body: reason (required), note (required for OTHER)."""
    require_flag_table()
    body = reject_actor_fields(json_body())
    reason = body_choice(body, "reason", REASONS)
    note = optional_text(body, "note")
    if reason == "OTHER" and note is None:
        raise ApiError(400, "note is required when reason is OTHER")

    batch = fetch_one("""
        SELECT status, qty_remaining - qty_reserved AS qty_available,
               (expiry_date IS NOT NULL AND expiry_date < CURDATE()) AS is_expired
        FROM inventory_batch WHERE batch_id = :batch_id
    """, batch_id=batch_id)
    if batch is None:
        raise ApiError(404, f"Batch {batch_id} not found")
    if batch["status"] not in ("ACTIVE", "LOW_STOCK"):
        raise ApiError(409, f"Batch {batch_id} is {batch['status']}; only ACTIVE or LOW_STOCK batches can be flagged")
    if batch["is_expired"]:
        raise ApiError(409, f"Batch {batch_id} is past its expiry date")
    if batch["qty_available"] <= 0:
        raise ApiError(409, f"Batch {batch_id} has no unreserved stock")
    existing = fetch_scalar("SELECT flag_id FROM batch_review_flag WHERE open_batch_id = :b", b=batch_id)
    if existing is not None:
        raise ApiError(409, f"Batch {batch_id} already has an open review flag (#{existing})")

    try:
        result = db.session.execute(text("""
            INSERT INTO batch_review_flag (batch_id, reason, note, flagged_by)
            VALUES (:batch_id, :reason, :note, :flagged_by)
        """), {"batch_id": batch_id, "reason": reason, "note": note, "flagged_by": actor_name()})
        flag_id = result.lastrowid
        if workflow_installed():                    # Phase 5.5: same transaction as the flag row
            record_flag_event(action="FLAG_RAISED", flag_id=flag_id, batch_id=batch_id,
                              from_status=None, to_status="OPEN", detail=reason)
        db.session.commit()
    except IntegrityError as error:                 # concurrent flag on the same batch
        db.session.rollback()
        if getattr(error.orig, "args", [None])[0] == 1062:
            raise ApiError(409, f"Batch {batch_id} already has an open review flag") from None
        raise
    return jsonify({"data": flag_row(flag_id)}), 201


@flag_api.post("/flags/<int:flag_id>/resolve")
@roles(MANAGER)
def resolve_flag(flag_id):
    """Manager closes an OPEN flag. Optional body: note (resolution note); with Phase 5.5
    installed also outcome (FLAG_OUTCOMES) and donation_id (a donation of the flagged batch),
    stored in the FLAG_RESOLVED workflow event, never in batch_review_flag."""
    require_flag_table()
    body = reject_actor_fields(optional_body())
    note = optional_text(body, "note")
    outcome = body_choice(body, "outcome", FLAG_OUTCOMES, required=False)
    donation_id = body_int(body, "donation_id", required=False, minimum=1)
    installed = workflow_installed()
    if (outcome or donation_id) and not installed:
        raise ApiError(503, "Resolution outcomes need the Phase 5.5 workflow migration "
                            "(db/migrations/phase5_5_001_workflow_events.sql)")
    flag = flag_row(flag_id)                        # 404 if missing
    if donation_id is not None:
        owner = fetch_scalar("SELECT batch_id FROM donation WHERE donation_id = :d", d=donation_id)
        if owner != flag["batch_id"]:
            raise ApiError(400, f"Donation {donation_id} does not belong to batch {flag['batch_id']}")
    result = db.session.execute(text("""
        UPDATE batch_review_flag
        SET status = 'RESOLVED', resolved_by = :by, resolved_at = NOW(), resolution_note = :note
        WHERE flag_id = :flag_id AND status = 'OPEN'
    """), {"by": actor_name(), "note": note, "flag_id": flag_id})
    if result.rowcount != 1:                        # no transition -> no event
        db.session.rollback()
        raise ApiError(409, f"Flag {flag_id} is already resolved")
    if installed:                                   # same transaction as the status change
        record_flag_event(action="FLAG_RESOLVED", flag_id=flag_id, batch_id=flag["batch_id"],
                          from_status="OPEN", to_status="RESOLVED", detail=outcome, donation_id=donation_id)
    db.session.commit()
    return jsonify({"data": flag_row(flag_id)})

