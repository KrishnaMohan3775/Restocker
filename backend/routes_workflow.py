"""Phase 5.5 cross-role workflow endpoints.

  GET  /api/batches/<id>/donation-eligibility   MANAGER   the donation rules for one batch, from
                                                          v_donation_batch_eligibility (the view the
                                                          matching procedure itself uses)
  POST /api/batches/<id>/match                  MANAGER   sp_match_donations_for(batch): the same
                                                          procedure and rules as store-wide matching;
                                                          no parameter can relax a rule
  GET  /api/workflow/events                     MANAGER, STAFF, NGO   audit trail (role-scoped)
  GET  /api/workflow/summary                    MANAGER   pipeline counts, open flags, recent events

Visibility of events:
  MANAGER  everything, including actor e-mail and user id.
  STAFF    batch_id or flag_id timelines; actors shown by role label only; no NGO id, no
           manager e-mail, no free text from NGOs.
  NGO      donation_id timelines of its OWN offers only (others 404), from the offer onwards;
           actors by role label.
Without the Phase 5.5 migration these endpoints answer 503; existing endpoints are unaffected.
"""

from flask import Blueprint, jsonify

from auth import MANAGER, NGO, STAFF, current_user, roles
from db_utils import ApiError, call_procedure, fetch_all, fetch_one, fetch_scalar, query_int, require_found
from routes_donations import donation_select, optional_body, visible_donation
from workflow_events import workflow_installed

workflow_api = Blueprint("workflow_api", __name__, url_prefix="/api")

NOT_INSTALLED = ("The workflow features are not installed in this database "
                 "(apply db/migrations/phase5_5_001_workflow_events.sql with demo/apply_phase5_5.py)")

# Display labels for the rule columns of v_donation_batch_eligibility. The rules themselves are
# evaluated only by the view; these strings just describe them.
RULES = (
    ("risk_ok", "Operational risk score is at least 0.70", "risk_score"),
    ("expiry_ok", "At least 2 full days to expiry", "days_to_expiry"),
    ("stock_ok", "Unreserved stock is available", "qty_unreserved"),
    ("weight_ok", "Product has a unit weight (needed for NGO capacity)", "unit_weight_kg"),
    ("status_ok", "Batch is ACTIVE or LOW_STOCK", "status"),
    ("no_open_donation", "No open donation for this batch", None),
)
ROLE_LABEL = {"MANAGER": "Manager", "STAFF": "Staff", "NGO": "NGO", "SYSTEM": "System"}
NGO_VISIBLE_STATUSES = ("OFFERED", "ACCEPTED", "REJECTED", "PICKED_UP", "CANCELLED", "EXPIRED")


def require_installed():
    if not workflow_installed():
        raise ApiError(503, NOT_INSTALLED)
    present = fetch_scalar("""
        SELECT (SELECT COUNT(*) FROM information_schema.TABLES      -- visible with SELECT (least privilege)
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'v_donation_batch_eligibility'
                   AND TABLE_TYPE = 'VIEW')
             + (SELECT COUNT(*) FROM information_schema.ROUTINES
                 WHERE ROUTINE_SCHEMA = DATABASE() AND ROUTINE_NAME = 'sp_match_donations_for')
    """)
    if present != 2:
        raise ApiError(503, NOT_INSTALLED)


def flags_installed():
    return bool(fetch_scalar("SELECT COUNT(*) FROM information_schema.TABLES "
                             "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'batch_review_flag'"))


def eligibility_row(batch_id):
    row = require_found(fetch_one("SELECT * FROM v_donation_batch_eligibility WHERE batch_id = :b", b=batch_id),
                        f"Batch {batch_id} not found")
    rules = [{"rule": key, "description": label, "passed": bool(row[key]),
              "value": row[field] if field else None} for key, label, field in RULES]
    return row, rules


# ---------------------------------------------------------------- eligibility and single-batch matching

@workflow_api.get("/batches/<int:batch_id>/donation-eligibility")
@roles(MANAGER)
def donation_eligibility(batch_id):
    require_installed()
    row, rules = eligibility_row(batch_id)
    open_donation = fetch_one(donation_select() + " WHERE d.batch_id = :b AND d.status IN "
                              "('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED') ORDER BY d.donation_id DESC LIMIT 1",
                              b=batch_id)
    return jsonify({"data": {
        "batch_id": batch_id, "product_name": row["product_name"], "category_name": row["category_name"],
        "status": row["status"], "expiry_date": row["expiry_date"], "days_to_expiry": row["days_to_expiry"],
        "risk_score": row["risk_score"], "qty_unreserved": row["qty_unreserved"],
        "eligible": bool(row["eligible"]), "rules": rules, "open_donation": open_donation,
        "decided_by": "v_donation_batch_eligibility (the rule set sp_match_donations uses)",
        "note": "NGO selection and capacity are decided by the matching procedure.",
    }})


@workflow_api.post("/batches/<int:batch_id>/match")
@roles(MANAGER)
def match_batch(batch_id):
    """Run the matching procedure for one batch. Takes no parameters: every rule is fixed."""
    require_installed()
    body = optional_body()
    if body:
        raise ApiError(400, "Matching takes no parameters; the database rules decide eligibility")
    row, rules = eligibility_row(batch_id)
    if not row["eligible"]:
        failed = [r for r in rules if not r["passed"]]
        raise ApiError(409, f"Batch {batch_id} is not eligible for donation: "
                            + "; ".join(r["description"].lower() for r in failed) + " is not met",
                       {"failed_rules": failed, "rules": rules})
    rows, _ = call_procedure("sp_match_donations_for", batch_id)
    created = rows[0]["donations_created"] if rows else 0
    if not created:
        raise ApiError(409, f"Batch {batch_id} is eligible, but no verified NGO that accepts "
                            f"{row['category_name']} has capacity on the pickup date {row['expiry_date']}",
                       {"failed_rules": [], "rules": rules})
    donation = fetch_one(donation_select() + " WHERE d.batch_id = :b AND d.status = 'PENDING_APPROVAL' "
                         "ORDER BY d.donation_id DESC LIMIT 1", b=batch_id)
    return jsonify({"data": {"donations_created": created, "donation": donation}}), 201


# ---------------------------------------------------------------- audit trail

EVENT_SELECT = """
    SELECT event_id, occurred_at, entity_type, action, from_status, to_status, batch_id, donation_id,
           flag_id, ngo_id, actor_role, actor_user_id, actor_email, detail
    FROM workflow_event
"""


def present_event(e, viewer_role):
    label = ROLE_LABEL.get(e["actor_role"], e["actor_role"])
    if viewer_role == MANAGER:
        return {**e, "actor_label": label}
    out = {k: e[k] for k in ("event_id", "occurred_at", "entity_type", "action", "from_status", "to_status",
                             "batch_id", "donation_id", "flag_id", "actor_role")}
    if viewer_role == NGO:
        out["actor_label"] = "Your NGO" if e["actor_role"] == NGO else label
        out["detail"] = e["detail"] if e["entity_type"] == "DONATION" else None
    else:                                           # STAFF: no NGO free text, no ids of people
        out["actor_label"] = label
        out["detail"] = e["detail"] if e["entity_type"] == "FLAG" else None
    return out


@workflow_api.get("/workflow/events")
@roles(MANAGER, STAFF, NGO)
def workflow_events():
    """Exactly one of batch_id, donation_id, flag_id. Oldest first."""
    require_installed()
    role = current_user()["role"]
    filters = {k: query_int(k, minimum=1) for k in ("batch_id", "donation_id", "flag_id")}
    given = {k: v for k, v in filters.items() if v is not None}
    if len(given) != 1:
        raise ApiError(400, "Give exactly one of batch_id, donation_id or flag_id")
    (key, value), = given.items()

    if role == NGO:
        if key != "donation_id":
            raise ApiError(403, "NGO users can only view the timeline of their own donations")
        visible_donation(value)                     # 404 unless offered to this NGO
        rows = fetch_all(EVENT_SELECT + " WHERE donation_id = :v AND to_status IN :visible ORDER BY event_id",
                         v=value, visible=NGO_VISIBLE_STATUSES)
    elif role == STAFF and key == "donation_id":
        raise ApiError(403, "Staff can view batch and flag timelines")
    elif key == "flag_id":
        if not flags_installed():
            raise ApiError(503, "Review flags are not installed in this database")
        flag = require_found(fetch_one("SELECT batch_id, flagged_at FROM batch_review_flag WHERE flag_id = :f", f=value),
                             f"Flag {value} not found")
        rows = fetch_all(EVENT_SELECT + " WHERE flag_id = :f OR (entity_type = 'DONATION' AND batch_id = :b "
                                        "AND occurred_at >= :since) ORDER BY event_id",
                         f=value, b=flag["batch_id"], since=flag["flagged_at"])
    else:
        rows = fetch_all(EVENT_SELECT + f" WHERE {key} = :v ORDER BY event_id", v=value)
    return jsonify({"data": [present_event(r, role) for r in rows], "count": len(rows)})


@workflow_api.get("/workflow/summary")
@roles(MANAGER)
def workflow_summary():
    """Pipeline counts, open staff flags with their current eligibility, and recent events."""
    require_installed()
    donations = {r["status"]: r["n"] for r in fetch_all("SELECT status, COUNT(*) AS n FROM donation GROUP BY status")}
    flags, open_flags = None, []
    if flags_installed():
        flags = {r["status"]: r["n"] for r in fetch_all("SELECT status, COUNT(*) AS n FROM batch_review_flag GROUP BY status")}
        open_flags = fetch_all("""
            SELECT f.flag_id, f.batch_id, f.reason, f.flagged_at, e.product_name, e.category_name,
                   e.risk_score, e.days_to_expiry, e.qty_unreserved, e.eligible, e.risk_ok, e.expiry_ok,
                   e.stock_ok, e.weight_ok, e.status_ok, e.no_open_donation,
                   (SELECT d.donation_id FROM donation d WHERE d.batch_id = f.batch_id
                     ORDER BY d.donation_id DESC LIMIT 1) AS latest_donation_id,
                   (SELECT d.status FROM donation d WHERE d.batch_id = f.batch_id
                     ORDER BY d.donation_id DESC LIMIT 1) AS latest_donation_status
            FROM batch_review_flag f
            JOIN v_donation_batch_eligibility e ON e.batch_id = f.batch_id
            WHERE f.status = 'OPEN'
            ORDER BY f.flagged_at, f.flag_id
        """)
        for f in open_flags:
            f["eligible"] = bool(f["eligible"])
            f["failed_rules"] = [label for key, label, _ in RULES if not f.pop(key)]
    recent = fetch_all("""
        SELECT w.event_id, w.occurred_at, w.entity_type, w.action, w.from_status, w.to_status, w.batch_id,
               w.donation_id, w.flag_id, w.ngo_id, w.actor_role, w.actor_user_id, w.actor_email, w.detail,
               p.name AS product_name
        FROM workflow_event w
        JOIN inventory_batch b ON b.batch_id = w.batch_id
        JOIN product p ON p.product_id = b.product_id
        ORDER BY w.event_id DESC LIMIT 30
    """)
    return jsonify({"data": {"donations_by_status": donations, "flags_by_status": flags,
                             "open_flags": open_flags,
                             "recent_events": [{**present_event({k: v for k, v in r.items() if k != "product_name"}, MANAGER),
                                                "product_name": r["product_name"]} for r in recent]}})
