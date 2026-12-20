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

# category_name, expiry_date, original_price and days_to_pickup_deadline (Phase 5.4, read only):
# batch facts an NGO needs to judge its own offer, since NGO users cannot read /api/batches or
# /api/products. days_to_pickup_deadline = DATEDIFF(pickup_by, CURDATE()), the same date rule
# sp_accept_donation applies.
DONATION_COLUMNS = """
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
        d.cancelled_at,
        c.name AS category_name,
        b.expiry_date,
        b.original_price,
        DATEDIFF(d.pickup_by, CURDATE()) AS days_to_pickup_deadline"""
DONATION_FROM = """
    FROM donation d
    JOIN inventory_batch b ON b.batch_id = d.batch_id
    JOIN product p ON p.product_id = b.product_id
    JOIN category c ON c.category_id = p.category_id
    JOIN ngo n ON n.ngo_id = d.ngo_id
"""
DONATION_SELECT = DONATION_COLUMNS + DONATION_FROM

# Phase 8 offer rounds (db/migrations/phase8_001_donation_offer_rounds.sql): the terms each round was
# offered on, and whether a later round replaced it. Only selected where the migration is installed.
# superseded_by_round is safe for NGOs (a round number); the linked donation ids are manager-only,
# because a replacing round may be offered to a different NGO.
OFFER_TERMS_COLUMNS = """,
        d.offer_original_price,
        d.offer_discount_percent,
        d.offer_round,
        (SELECT s.offer_round FROM donation s WHERE s.previous_donation_id = d.donation_id) AS superseded_by_round"""
OFFER_LINK_COLUMNS = """,
        d.previous_donation_id,
        (SELECT s.donation_id FROM donation s WHERE s.previous_donation_id = d.donation_id) AS superseded_by_donation_id"""


def offer_rounds_installed():
    """True when the Phase 8 offer-round columns exist (cached for the request)."""
    from flask import g, has_request_context
    if has_request_context() and "offer_rounds_installed" in g:
        return g.offer_rounds_installed
    present = bool(fetch_one("SELECT 1 AS x FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
                             "AND TABLE_NAME = 'donation' AND COLUMN_NAME = 'offer_discount_percent'"))
    if has_request_context():
        g.offer_rounds_installed = present
    return present


def donation_select(for_ngo=None):
    """DONATION_SELECT plus the offer-round terms when the migration is installed."""
    if not offer_rounds_installed():
        return DONATION_SELECT
    if for_ngo is None:
        for_ngo = ngo_scope() is not None
    return DONATION_COLUMNS + OFFER_TERMS_COLUMNS + ("" if for_ngo else OFFER_LINK_COLUMNS) + DONATION_FROM


def get_donation_row(donation_id, for_ngo=None):
    return fetch_one(donation_select(for_ngo) + " WHERE d.donation_id = :d", d=donation_id)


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
    return paginate(donation_select() + " WHERE " + " AND ".join(where), "d.donation_id DESC", params)


def timeline(row):
    """Status history rebuilt from the recorded lifecycle timestamps (no extra storage)."""
    events = [{"event": "MATCHED", "at": None, "by": "sp_match_donations"}]
    if row["approved_at"]:
        events.append({"event": "APPROVED_OFFERED", "at": row["approved_at"], "by": row["approved_by"]})
    if row["responded_at"]:
        events.append({"event": "REJECTED" if row["status"] == "REJECTED" else "ACCEPTED",
                       "at": row["responded_at"], "by": "NGO"})
    if row["picked_up_at"]:
        events.append({"event": "PICKED_UP", "at": row["picked_up_at"], "by": None})
    if row["cancelled_at"]:
        events.append({"event": "CANCELLED", "at": row["cancelled_at"], "by": row["cancelled_by"]})
    if row["status"] == "EXPIRED":
        events.append({"event": "EXPIRED", "at": None, "by": "sp_expire_donations"})
    return events


@donation_api.get("/donations/<int:donation_id>")
@roles(MANAGER, NGO)
def get_donation(donation_id):
    row = visible_donation(donation_id)
    return jsonify({"data": {**row, "timeline": timeline(row)}})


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

# Booked capacity uses the same unit and rule as sp_match_donations: kg = qty x unit_weight_kg of
# open donations (PENDING_APPROVAL, OFFERED, ACCEPTED), per pickup date.
BOOKED_KG = f"""(SELECT COALESCE(SUM(d.qty * p.unit_weight_kg), 0) FROM donation d
                  JOIN inventory_batch b ON b.batch_id = d.batch_id
                  JOIN product p ON p.product_id = b.product_id
                  WHERE d.ngo_id = n.ngo_id AND d.status IN {OPEN_STATUSES} {{extra}})"""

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
          WHERE d.ngo_id = n.ngo_id AND d.status IN {OPEN_STATUSES}) AS open_donations,
        ROUND({BOOKED_KG.format(extra="")}, 3) AS open_donation_kg,
        ROUND({BOOKED_KG.format(extra="AND d.pickup_by = CURDATE()")}, 3) AS booked_kg_today,
        ROUND(n.capacity_kg_per_day - {BOOKED_KG.format(extra="AND d.pickup_by = CURDATE()")}, 3)
            AS remaining_capacity_kg_today
    FROM ngo n
"""
NGO_PROFILE_FIELDS_NOT_IN_SCHEMA = ["address", "contact"]   # ngo table has no such columns


def coordinate_issue(lat, lng):
    if lat is None or lng is None:
        return "missing"
    if not (-90 <= float(lat) <= 90 and -180 <= float(lng) <= 180):
        return "out_of_range"
    return None


def format_ngo(row):
    raw = row.get("accepts_categories")
    row["accepts_categories"] = json.loads(raw) if isinstance(raw, str) else raw
    row["accepts_all_categories"] = row["accepts_categories"] is None
    row["is_verified"] = bool(row["is_verified"])
    row["eligible_for_matching"] = bool(row["eligible_for_matching"])
    issue = coordinate_issue(row["lat"], row["lng"])
    row["has_valid_coordinates"] = issue is None
    row["coordinate_issue"] = issue
    row["coordinate_source"] = "mysql ngo.lat/ngo.lng"
    return row


def ngo_filters():
    """WHERE clauses for ?verified=, ?category=, ?q=, ?eligible=, ?bbox=min_lat,min_lng,max_lat,max_lng."""
    where, params = [], {}
    verified = request.args.get("verified")
    if verified not in (None, ""):
        if verified.lower() not in ("true", "false"):
            raise ApiError(400, "verified must be true or false")
        where.append("n.is_verified = :verified")
        params["verified"] = 1 if verified.lower() == "true" else 0
    eligible = request.args.get("eligible")
    if eligible not in (None, ""):
        if eligible.lower() not in ("true", "false"):
            raise ApiError(400, "eligible must be true or false")
        where.append("(n.is_verified = 1 AND n.capacity_kg_per_day > 0) = :eligible")
        params["eligible"] = 1 if eligible.lower() == "true" else 0
    category = request.args.get("category")
    if category not in (None, ""):
        known = fetch_one("SELECT name FROM category WHERE name = :c", c=category)
        if known is None:
            raise ApiError(400, f"unknown category {category!r}")
        # same rule as sp_match_donations: NULL accepts every category
        where.append("(n.accepts_categories IS NULL OR JSON_CONTAINS(n.accepts_categories, JSON_QUOTE(:category)))")
        params["category"] = known["name"]
    q = request.args.get("q")
    if q not in (None, ""):
        if len(q) > 100:
            raise ApiError(400, "q must be at most 100 characters")
        where.append("n.name LIKE :q")
        params["q"] = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    bbox = request.args.get("bbox")
    if bbox not in (None, ""):
        try:
            min_lat, min_lng, max_lat, max_lng = (float(x) for x in bbox.split(","))
        except ValueError:
            raise ApiError(400, "bbox must be min_lat,min_lng,max_lat,max_lng") from None
        if not (-90 <= min_lat <= max_lat <= 90 and -180 <= min_lng <= max_lng <= 180):
            raise ApiError(400, "bbox coordinates are out of range or inverted")
        where.append("n.lat BETWEEN :min_lat AND :max_lat AND n.lng BETWEEN :min_lng AND :max_lng")
        params.update(min_lat=min_lat, max_lat=max_lat, min_lng=min_lng, max_lng=max_lng)
    return where, params


def query_ngos():
    where, params = ngo_filters()
    sql_where = (" WHERE " + " AND ".join(where)) if where else ""
    return [format_ngo(r) for r in fetch_all(NGO_SELECT + sql_where + " ORDER BY n.ngo_id", **params)]


@donation_api.get("/ngos")
@roles(MANAGER)
def list_ngos():
    rows = query_ngos()
    return jsonify({"data": rows, "count": len(rows), "units": {"capacity": "kg per pickup day"},
                    "unavailable_fields": NGO_PROFILE_FIELDS_NOT_IN_SCHEMA})


@donation_api.get("/ngos/map")
@roles(MANAGER)
def ngo_map():
    """Map markers: only NGOs with valid stored coordinates (never generated). NGOs without
    coordinates are listed separately so the UI can show them outside the map."""
    rows = query_ngos()
    keys = ("ngo_id", "name", "lat", "lng", "is_verified", "accepts_categories", "accepts_all_categories",
            "capacity_kg_per_day", "remaining_capacity_kg_today", "open_donations", "eligible_for_matching")
    markers = [{k: r[k] for k in keys} for r in rows if r["has_valid_coordinates"]]
    without = [{"ngo_id": r["ngo_id"], "name": r["name"], "coordinate_issue": r["coordinate_issue"]}
               for r in rows if not r["has_valid_coordinates"]]
    return jsonify({"data": markers, "count": len(markers), "without_coordinates": without,
                    "coordinate_source": "mysql ngo.lat/ngo.lng", "units": {"capacity": "kg per pickup day"}})


@donation_api.get("/batches/<int:batch_id>/donation-recommendations")
@roles(MANAGER)
def batch_donation_recommendations(batch_id):
    """NGO recommendations for one batch, as produced by sp_match_donations.

    The procedure alone decides eligibility (>= 2 days to expiry, risk_score >= 0.70,
    unreserved stock, ACTIVE/LOW_STOCK, no open donation, verified NGO with capacity,
    category accepted) and the offer price (50% of original_price). This endpoint does
    not re-implement it: it reports the procedure's PENDING_APPROVAL matches for the batch
    and the batch's other open donations. Run POST /api/donations/match to refresh.
    """
    batch = require_found(fetch_one("""
        SELECT b.batch_id, b.product_id, p.name AS product_name, c.name AS category,
               b.qty_remaining, b.qty_reserved, b.qty_remaining - b.qty_reserved AS qty_unreserved,
               b.expiry_date, DATEDIFF(b.expiry_date, CURDATE()) AS days_to_expiry,
               b.original_price, b.current_price, b.risk_score, b.status
        FROM inventory_batch b
        JOIN product p ON p.product_id = b.product_id
        JOIN category c ON c.category_id = p.category_id
        WHERE b.batch_id = :b""", b=batch_id), f"Batch {batch_id} not found")
    donations = fetch_all(donation_select() + f" WHERE d.batch_id = :b AND d.status IN {OPEN_STATUSES}"
                          " ORDER BY d.donation_id", b=batch_id)
    pending = [d for d in donations if d["status"] == "PENDING_APPROVAL"]
    ngo_ids = sorted({d["ngo_id"] for d in donations})
    id_list = ", ".join(str(int(i)) for i in ngo_ids)          # integers from the database
    ngos = {r["ngo_id"]: r for r in (format_ngo(x) for x in fetch_all(
        NGO_SELECT + f" WHERE n.ngo_id IN ({id_list})"))} if ngo_ids else {}
    recommendations = [{"donation_id": d["donation_id"], "ngo_id": d["ngo_id"], "ngo_name": d["ngo_name"],
                        "qty": d["qty"], "weight_kg": d["weight_kg"], "pickup_by": d["pickup_by"],
                        "offer_unit_price": d["offer_unit_price"],
                        "ngo": {k: ngos[d["ngo_id"]][k] for k in ("lat", "lng", "has_valid_coordinates",
                                                                    "accepts_categories", "capacity_kg_per_day",
                                                                    "is_verified")},
                        "next_action": "POST /api/donations/%d/approve or /cancel" % d["donation_id"]}
                       for d in pending]
    return jsonify({"data": {
        "batch": batch,
        "recommendations": recommendations,
        "open_donations": [d for d in donations if d["status"] != "PENDING_APPROVAL"],
        "matched": bool(pending),
        "decided_by": "sp_match_donations (database business rules)",
        "offer_price_rule": "offer_unit_price = 50% of the batch original_price (set by the procedure); "
                            "after an unaccepted round a manager may escalate in 5% steps up to 70%",
        "advisory_ml": None,
        "advisory_ml_note": ("Synthetic ML risk predictions (GET /api/risk/batches) refer to synthetic dataset "
                             "batch IDs, not to operational batches, and never affect eligibility."),
    }, "message": None if pending or donations else
        "No open recommendation for this batch; sp_match_donations creates one only if the batch is eligible "
        "(run POST /api/donations/match)"})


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
