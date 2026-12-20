"""Phase 8: manager-controlled NGO donation discount escalation.

  GET  /api/donations/<id>/escalation   MANAGER   current offer terms, the allowed levels with their prices,
                                                  and whether this round can be escalated (with reasons)
  POST /api/donations/<id>/escalate     MANAGER   body {"discount_percent": <next level>, "confirm": true}
                                                  -> sp_escalate_donation_offer

An offer round is priced from the batch ORIGINAL selling price: round 1 is 50% off (sp_match_donations_for);
each escalation adds exactly 5%, up to the hard maximum of 70%. Only a round that closed without
acceptance (REJECTED by the NGO, or EXPIRED) and is still the batch's latest donation can be escalated,
and the batch must still meet every donation eligibility rule. Nothing is escalated automatically.

The stored procedure is the source of truth: it re-checks every rule under row locks, creates the next
round as a NEW donation row (OFFERED, stock reserved) linked to the closed one, and never modifies the
closed round. The checks here only validate the request early and explain the state to the manager.
Without the Phase 8 migration these endpoints answer 503.
"""

from decimal import ROUND_HALF_UP, Decimal

from flask import Blueprint, jsonify

from auth import MANAGER, actor_name, roles
from db_utils import ApiError, body_int, call_procedure, fetch_one, fetch_scalar, json_body, require_found
from routes_donations import get_donation_row, offer_rounds_installed, reject_actor_fields
from routes_workflow import RULES

escalation_api = Blueprint("escalation_api", __name__, url_prefix="/api")

ALLOWED_DISCOUNTS = (50, 55, 60, 65, 70)
STEP = 5
MIN_DISCOUNT, MAX_DISCOUNT = ALLOWED_DISCOUNTS[0], ALLOWED_DISCOUNTS[-1]
NOT_INSTALLED = ("Discount escalation is not installed in this database "
                 "(apply db/migrations/phase8_001_donation_offer_rounds.sql with demo/apply_offer_escalation.py)")


def require_installed():
    if not offer_rounds_installed() or not fetch_scalar(
            "SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = DATABASE() "
            "AND ROUTINE_NAME = 'sp_escalate_donation_offer'"):
        raise ApiError(503, NOT_INSTALLED)


def offer_price(original, discount):
    """ROUND(original * (100 - discount) / 100, 2) exactly as the procedure computes it (MySQL DECIMAL
    ROUND is half away from zero; prices are never negative)."""
    value = Decimal(str(original)) * (100 - discount) / 100
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def escalation_state(row):
    """Why this round can or cannot be escalated. Advisory: sp_escalate_donation_offer decides."""
    status, discount = row["status"], row["offer_discount_percent"]
    reasons = []
    if status == "OFFERED":
        reasons.append("The current offer is still active. It can be escalated only after the NGO rejects it "
                       "or it expires.")
    elif status in ("ACCEPTED", "PICKED_UP"):
        reasons.append("The offer was accepted; its discount and price are locked.")
    elif status == "CANCELLED":
        reasons.append("Cancelled donations cannot be escalated.")
    elif status == "PENDING_APPROVAL":
        reasons.append("This recommendation has not been offered to an NGO yet.")
    elif row["offered_at"] is None:
        reasons.append("This donation was never offered to an NGO.")
    if discount is None:
        reasons.append("The offer terms of this donation were not recorded, so it cannot be escalated.")
    elif discount >= MAX_DISCOUNT:
        reasons.append(f"The offer is already at the maximum discount ({MAX_DISCOUNT}%).")
    if row.get("superseded_by_donation_id"):
        reasons.append(f"Already escalated: donation #{row['superseded_by_donation_id']} "
                       f"(round {row['superseded_by_round']}) replaced this offer.")
    else:
        newer = fetch_one("SELECT donation_id, status FROM donation WHERE batch_id = :b AND donation_id > :d "
                          "ORDER BY donation_id DESC LIMIT 1", b=row["batch_id"], d=row["donation_id"])
        if newer:
            reasons.append(f"A newer donation (#{newer['donation_id']}, {newer['status']}) exists for this batch.")

    batch_rules = None
    if not reasons:                                  # the batch rules matter only for a closed, current round
        elig = fetch_one("SELECT * FROM v_donation_batch_eligibility WHERE batch_id = :b", b=row["batch_id"])
        if elig:
            batch_rules = [{"rule": key, "description": label, "passed": bool(elig[key]),
                            "value": elig[field] if field else None} for key, label, field in RULES]
            reasons += [f"Batch rule not met: {r['description']}." for r in batch_rules if not r["passed"]]
    return reasons, batch_rules


def escalation_payload(row):
    reasons, batch_rules = escalation_state(row)
    discount, original = row["offer_discount_percent"], row["offer_original_price"]
    next_discount = discount + STEP if discount is not None and discount < MAX_DISCOUNT else None
    levels = [{
        "discount_percent": d,
        "offer_unit_price": offer_price(original, d) if original is not None else None,
        "is_current": d == discount,
        "selectable": not reasons and d == next_discount,
    } for d in ALLOWED_DISCOUNTS]
    return {
        "donation_id": row["donation_id"], "batch_id": row["batch_id"], "product_name": row["product_name"],
        "ngo_name": row["ngo_name"], "status": row["status"], "offer_round": row["offer_round"],
        "original_price": original, "current_discount_percent": discount,
        "current_offer_unit_price": row["offer_unit_price"],
        "eligible": not reasons, "reasons": reasons, "batch_rules": batch_rules,
        "next_discount_percent": next_discount if not reasons else None,
        "min_discount_percent": MIN_DISCOUNT, "max_discount_percent": MAX_DISCOUNT, "step_percent": STEP,
        "allowed_discounts": list(ALLOWED_DISCOUNTS), "levels": levels,
        "price_basis": "batch original selling price (not the markdown price)",
        "decided_by": "sp_escalate_donation_offer (re-checks every rule under row locks)",
        "note": "The revised offer goes to the NGO chosen by the matching rule (verified, accepts the category, "
                "capacity on the pickup date); the procedure checks capacity when you confirm.",
    }


@escalation_api.get("/donations/<int:donation_id>/escalation")
@roles(MANAGER)
def get_escalation(donation_id):
    require_installed()
    row = require_found(get_donation_row(donation_id, for_ngo=False), f"Donation {donation_id} not found")
    return jsonify({"data": escalation_payload(row)})


@escalation_api.post("/donations/<int:donation_id>/escalate")
@roles(MANAGER)
def escalate(donation_id):
    """Open the next offer round. Body: discount_percent (the next 5% level) and confirm: true.
    The escalating manager is the authenticated user."""
    require_installed()
    body = reject_actor_fields(json_body())
    unknown = sorted(set(body) - {"discount_percent", "confirm"})
    if unknown:
        raise ApiError(400, f"Unknown field(s): {', '.join(unknown)}")
    if body.get("confirm") is not True:
        raise ApiError(400, "Escalation must be explicitly confirmed (confirm: true)")
    discount = body_int(body, "discount_percent")
    if discount not in ALLOWED_DISCOUNTS:
        raise ApiError(400, "discount_percent must be one of 50, 55, 60, 65 or 70")
    rows, _ = call_procedure("sp_escalate_donation_offer", donation_id, discount, actor_name())
    new_id = rows[0]["donation_id"]
    return jsonify({"data": {"previous": get_donation_row(donation_id, for_ngo=False),
                             "donation": get_donation_row(new_id, for_ngo=False)},
                    "message": rows[0]["result"]}), 201
