"""Donation and NGO endpoints.

Every state change is delegated to the donation procedures, which own the
lifecycle rules and reservation accounting:

  PENDING_APPROVAL --approve--> OFFERED   (stock reserved)
  OFFERED          --accept---> ACCEPTED  (no inventory change)
  OFFERED          --reject---> REJECTED  (reservation released)
  ACCEPTED         --pickup---> PICKED_UP (stock + reservation deducted)
  PENDING_APPROVAL / OFFERED / ACCEPTED --cancel / expire--> CANCELLED / EXPIRED

Procedure errors map to 400 (5400), 404 (5404) and 409 (5409).

Identity: the acting user always comes from the bearer token; requests
that try to supply approved_by / cancelled_by are rejected (400).
NGO users only see and act on donations offered to their own NGO
(ngo_id from their account, offered_at set); other donations are 404.
"""

import json

from flask import Blueprint, jsonify, request

from auth import MANAGER, NGO, actor_name, current_user, roles
from db_utils import (
    ApiError,
    body_int,
    body_str,
    call_procedure,
    fetch_all,
    fetch_one,
    json_body,
    paginate,
    query_choice,
    query_int,
    require_found,
)

donation_api = Blueprint("donation_api", __name__, url_prefix="/api")

DONATION_STATUSES = ("PENDING_APPROVAL", "OFFERED", "ACCEPTED", "REJECTED",
                     "PICKED_UP", "CANCELLED", "EXPIRED")
OPEN_STATUSES = "('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')"

DONATION_SELECT = """
    SELECT
        d.donation_id,
        d.batch_id,
        b.product_id,
        p.name AS product_name,
        d.ngo_id,
        n.name AS ngo_name,
        d.qty,
        ROUND(d.qty * p.unit_weight_kg, 3) AS weight_kg,
        d.status,
        d.pickup_by,
        d.offer_unit_price,
        d.offered_at,
        d.approved_by,
        d.approved_at,
        d.responded_at,
        d.picked_up_qty,
        d.picked_up_at,
        d.rejection_reason,
        d.cancelled_by,
        d.cancelled_at
    FROM donation d
    JOIN inventory_batch b ON b.batch_id = d.batch_id
    JOIN product p ON p.product_id = b.product_id
    JOIN ngo n ON n.ngo_id = d.ngo_id
"""


def get_donation_row(donation_id):
    return fetch_one(DONATION_SELECT + " WHERE d.donation_id = :d", d=donation_id)


def optional_body():
    """JSON object body, or {} when no body was sent."""
    if not request.get_data():
        return {}
    return json_body()


ACTOR_FIELDS = ("approved_by", "cancelled_by", "actor", "user", "user_id")


def reject_actor_fields(body):
    supplied = sorted(set(body) & set(ACTOR_FIELDS))
    if supplied:
        raise ApiError(400, f"{', '.join(supplied)} cannot be supplied; the authenticated user is recorded")
    return body


def ngo_scope():
    """ngo_id the current user is restricted to, or None for managers."""
    user = current_user()
    return user["ngo_id"] if user["role"] == NGO else None


def visible_donation(donation_id):
    """The donation if the current user may see it, else 404."""
    row = get_donation_row(donation_id)
    scope = ngo_scope()
    if row is None or (scope is not None and (row["ngo_id"] != scope or row["offered_at"] is None)):
        raise ApiError(404, f"Donation {donation_id} not found")
    return row


def transition(procedure, donation_id, *args):
    rows, _ = call_procedure(procedure, donation_id, *args)
    message = rows[0]["result"] if rows else None
    return jsonify({"data": get_donation_row(donation_id), "message": message})


# ---------------------------------------------------------------
# Donations
# ---------------------------------------------------------------

@donation_api.post("/donations/match")
@roles(MANAGER)
def match_donations():
    """Create PENDING_APPROVAL offers for eligible batches (sp_match_donations)."""
    rows, _ = call_procedure("sp_match_donations")
    return jsonify({"data": {"donations_created": rows[0]["donations_created"]}})


@donation_api.post("/donations/expire")
@roles(MANAGER)
def expire_donations():
    """Expire overdue open donations and release their reservations."""
    rows, _ = call_procedure("sp_expire_donations")
    return jsonify({"data": rows[0]})


@donation_api.get("/donations")
@roles(MANAGER, NGO)
def list_donations():
    where, params = ["1 = 1"], {}
    status = query_choice("status", DONATION_STATUSES)
    ngo_id = query_int("ngo_id", minimum=1)
    scope = ngo_scope()
    if scope is not None:
        if ngo_id is not None and ngo_id != scope:
            raise ApiError(403, "NGO users can only view their own donations")
        ngo_id = scope
        where.append("d.offered_at IS NOT NULL")      # offers only, not pending matches
    batch_id = query_int("batch_id", minimum=1)
    if status is not None:
        where.append("d.status = :status")
        params["status"] = status
    if ngo_id is not None:
        where.append("d.ngo_id = :ngo_id")
        params["ngo_id"] = ngo_id
    if batch_id is not None:
        where.append("d.batch_id = :batch_id")
        params["batch_id"] = batch_id
    return paginate(DONATION_SELECT + " WHERE " + " AND ".join(where), "d.donation_id DESC", params)


@donation_api.get("/donations/<int:donation_id>")
@roles(MANAGER, NGO)
def get_donation(donation_id):
    return jsonify({"data": visible_donation(donation_id)})


@donation_api.post("/donations/<int:donation_id>/approve")
@roles(MANAGER)
def approve_donation(donation_id):
    """Manager approval (no body needed). Reserves the donation quantity.
    approved_by is the authenticated manager."""
    reject_actor_fields(optional_body())
    return transition("sp_approve_donation", donation_id, actor_name())


@donation_api.post("/donations/<int:donation_id>/accept")
@roles(NGO)
def accept_donation(donation_id):
    """NGO acceptance of its own offer. Inventory is not changed."""
    reject_actor_fields(optional_body())
    visible_donation(donation_id)
    return transition("sp_accept_donation", donation_id)


@donation_api.post("/donations/<int:donation_id>/reject")
@roles(NGO)
def reject_donation(donation_id):
    """NGO rejection of its own offer. Optional body: reason. Releases the reservation."""
    body = reject_actor_fields(optional_body())
    reason = body_str(body, "reason", required=False, max_length=255)
    visible_donation(donation_id)
    return transition("sp_reject_donation", donation_id, reason)


@donation_api.post("/donations/<int:donation_id>/cancel")
@roles(MANAGER)
def cancel_donation(donation_id):
    """Manager cancellation before pickup (no body needed).
    cancelled_by is the authenticated manager."""
    reject_actor_fields(optional_body())
    return transition("sp_cancel_donation", donation_id, actor_name())


@donation_api.post("/donations/<int:donation_id>/pickup")
@roles(MANAGER)
def pickup_donation(donation_id):
    """Pickup completion. Body: picked_up_qty (must equal the donation qty)."""
    picked_up_qty = body_int(reject_actor_fields(json_body()), "picked_up_qty")
    return transition("sp_complete_donation_pickup", donation_id, picked_up_qty)


# ---------------------------------------------------------------
# NGOs
# ---------------------------------------------------------------

NGO_SELECT = f"""
    SELECT
        n.ngo_id,
        n.name,
        n.capacity_kg_per_day,
        n.lat,
        n.lng,
        n.accepts_categories,
        n.is_verified,
        (n.is_verified = 1 AND n.capacity_kg_per_day > 0) AS eligible_for_matching,
        (SELECT COUNT(*) FROM donation d
          WHERE d.ngo_id = n.ngo_id AND d.status IN {OPEN_STATUSES}) AS open_donations
    FROM ngo n
"""


def format_ngo(row):
    raw = row.get("accepts_categories")
    row["accepts_categories"] = json.loads(raw) if isinstance(raw, str) else raw
    row["is_verified"] = bool(row["is_verified"])
    row["eligible_for_matching"] = bool(row["eligible_for_matching"])
    return row


@donation_api.get("/ngos")
@roles(MANAGER)
def list_ngos():
    where = "WHERE n.is_verified = 1" if request.args.get("verified", "").lower() == "true" else ""
    rows = [format_ngo(r) for r in fetch_all(NGO_SELECT + where + " ORDER BY n.ngo_id")]
    return jsonify({"data": rows, "count": len(rows)})


@donation_api.get("/ngos/<int:ngo_id>")
@roles(MANAGER, NGO)
def get_ngo(ngo_id):
    scope = ngo_scope()
    if scope is not None and scope != ngo_id:
        raise ApiError(404, f"NGO {ngo_id} not found")
    row = require_found(fetch_one(NGO_SELECT + " WHERE n.ngo_id = :n", n=ngo_id), f"NGO {ngo_id} not found")
    row = format_ngo(row)
    # Capacity already booked by open donations, per upcoming pickup date.
    row["capacity_by_pickup_date"] = fetch_all(f"""
        SELECT
            d.pickup_by,
            ROUND(COALESCE(SUM(d.qty * p.unit_weight_kg), 0), 3) AS booked_kg,
            ROUND(n.capacity_kg_per_day - COALESCE(SUM(d.qty * p.unit_weight_kg), 0), 3) AS remaining_kg
        FROM donation d
        JOIN inventory_batch b ON b.batch_id = d.batch_id
        JOIN product p ON p.product_id = b.product_id
        JOIN ngo n ON n.ngo_id = d.ngo_id
        WHERE d.ngo_id = :n
          AND d.status IN {OPEN_STATUSES}
          AND d.pickup_by >= CURDATE()
        GROUP BY d.pickup_by, n.capacity_kg_per_day
        ORDER BY d.pickup_by
    """, n=ngo_id)
    return jsonify({"data": row})
