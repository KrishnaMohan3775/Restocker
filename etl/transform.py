"""Transformation: MySQL rows -> MongoDB documents.

Representation rules (documented in etl/README.md):
* DECIMAL -> float (prices have 2 decimals, risk/fractions 4; values are exact
  at that precision). NULL -> null, never 0.
* DATE -> BSON datetime at 00:00 UTC (BSON has no date-only type).
* DATETIME -> BSON datetime (the generator's clock is UTC).
* TINYINT(1) flags -> bool; sale_id (BIGINT from UUID_SHORT) -> string.
* ngo.accepts_categories JSON -> list of names, or null (= accepts every category).
* Every document has a deterministic _id built from source keys.

Leakage separation: each source row is split by what was known when.
* batches            = receipt-time attributes only
* batch_final_state  = end-of-simulation state (UNSAFE as a feature)
* demand_observed    = what the store observed, split into opening (09:00) and
                       closing (21:00) groups; demand_ground_truth = latent demand
* snapshots          = 08:55 state, with risk_score kept as a separate 07:45 value
* products           = static attributes; the end-of-simulation list price is in
                       product_final_state
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
import json

RISK_TIME = time(7, 45)        # synthetic/README.md "Snapshot timing"
EXPIRY_RELEASE_TIME = time(6, 0)
OPENING_TIME = time(9, 0)      # synthetic/README.md daily timeline: sales 09:00-21:00
CLOSING_TIME = time(21, 0)


def num(value):
    return None if value is None else float(value) if isinstance(value, Decimal) else value


def day(value):
    return None if value is None else datetime(value.year, value.month, value.day)


def flag(value):
    return None if value is None else bool(value)


def _id(*parts):
    return ":".join(p.isoformat() if isinstance(p, (date, datetime)) else str(p) for p in parts)


# ---------------------------------------------------------------- reference
def category(r):
    return {"_id": r["category_id"], "category_id": r["category_id"], "name": r["name"],
            "is_perishable": flag(r["is_perishable"]), "shelf_life_days": r["shelf_life_days"]}


def supplier(r):
    return {"_id": r["supplier_id"], "supplier_id": r["supplier_id"], "name": r["name"],
            "lead_time_days": r["lead_time_days"]}


def product(r):
    return {"_id": r["product_id"], "product_id": r["product_id"], "name": r["name"],
            "category_id": r["category_id"], "category_name": r["category_name"],
            "is_perishable": flag(r["is_perishable"]), "shelf_life_days": r["shelf_life_days"],
            "supplier_id": r["supplier_id"], "supplier_name": r["supplier_name"],
            "supplier_lead_time_days": r["lead_time_days"], "unit_cost": num(r["unit_cost"]),
            "unit_weight_kg": num(r["unit_weight_kg"]), "reorder_level": r["reorder_level"]}
    # product.base_price is deliberately NOT here: it changes during the simulation and
    # the source only holds its END value -> product_final_state (final_state class).


def product_final(r, as_of):
    """End-of-simulation product values (UNSAFE as features; use list_price_history)."""
    return {"_id": r["product_id"], "product_id": r["product_id"], "as_of_date": day(as_of),
            "list_price_at_simulation_end": num(r["base_price"])}


def ngo(r):
    accepts = r["accepts_categories"]
    if isinstance(accepts, (bytes, str)):
        accepts = json.loads(accepts)
    return {"_id": r["ngo_id"], "ngo_id": r["ngo_id"], "name": r["name"],
            "capacity_kg_per_day": num(r["capacity_kg_per_day"]), "lat": num(r["lat"]), "lng": num(r["lng"]),
            "accepts_categories": accepts, "accepts_all_categories": accepts is None,
            "is_verified": flag(r["is_verified"])}


def list_price(r):
    return {"_id": _id(r["product_id"], r["effective_date"]), "product_id": r["product_id"],
            "effective_date": day(r["effective_date"]), "base_price": num(r["base_price"])}


# ---------------------------------------------------------------- batches
def batch(r):
    """Attributes fixed at receipt (safe once received_date <= prediction date)."""
    expiry = r["expiry_date"]
    return {"_id": r["batch_id"], "batch_id": r["batch_id"], "product_id": r["product_id"],
            "category_id": r["category_id"], "is_perishable": flag(r["is_perishable"]),
            "received_date": day(r["received_date"]), "expiry_date": day(expiry),
            "shelf_life_days": None if expiry is None else (expiry - r["received_date"]).days,
            "qty_received": r["qty_received"], "original_price": num(r["original_price"])}


def batch_final(r, as_of):
    """End-of-simulation state of inventory_batch (UNSAFE as a historical feature)."""
    return {"_id": r["batch_id"], "batch_id": r["batch_id"], "product_id": r["product_id"],
            "as_of_date": day(as_of), "qty_remaining": r["qty_remaining"], "qty_reserved": r["qty_reserved"],
            "current_price": num(r["current_price"]), "risk_score_final": num(r["risk_score"]),
            "status_final": r["status"]}


def outcome(r):
    """Batch outcome and labels (targets only; UNSAFE as features)."""
    return {"_id": r["batch_id"], "batch_id": r["batch_id"], "product_id": r["product_id"],
            "category_id": r["category_id"], "is_perishable": flag(r["is_perishable"]),
            "received_date": day(r["received_date"]), "expiry_date": day(r["expiry_date"]),
            "quantities": {
                "received": r["qty_received"],
                "sold": r["qty_sold"],
                "donated": r["qty_donated"],
                "expired_unsold": r["qty_expired_unsold"],      # waste (discarded at expiry)
                "remaining_end": r["qty_remaining_end"],        # still on sale at simulation end
                "reserved_end": r["qty_reserved_end"],          # subset of remaining_end
                "not_sold": r["qty_not_sold"],                  # received - sold = donated + waste + remaining
            },
            "outcome": r["outcome"], "outcome_date": day(r["outcome_date"]), "is_final": flag(r["is_final"]),
            "labels": {
                "unsold_risk_label": flag(r["unsold_risk_label"]),   # not sold to customers (incl. donated)
                "unsold_qty": r["unsold_qty"], "unsold_fraction": num(r["unsold_fraction"]),
                "waste_label": flag(r["waste_label"]),               # expired unsold only
                "waste_fraction": num(r["waste_fraction"]),
            }}


# ---------------------------------------------------------------- events
def sale_line(r):
    return {"_id": r["sale_line_id"], "sale_line_id": r["sale_line_id"], "sale_id": r["sale_id"],
            "batch_id": r["batch_id"], "product_id": r["product_id"], "sold_at": r["sale_date"],
            "sale_date": day(r["sale_date"].date()), "channel": r["channel"], "qty": r["qty"],
            "unit_price": num(r["unit_price"]), "discount_percent": num(r["discount"])}


def price_change(r):
    return {"_id": r["change_id"], "change_id": r["change_id"], "batch_id": r["batch_id"],
            "product_id": r["product_id"], "changed_at": r["changed_at"], "old_price": num(r["old_price"]),
            "new_price": num(r["new_price"]), "discount_percent": num(r["discount_percent"]),
            "reason": r["reason"]}


def donation(r):
    """Final donation record (status is the FINAL status: unsafe as a feature)."""
    return {"_id": r["donation_id"], "donation_id": r["donation_id"], "batch_id": r["batch_id"],
            "product_id": r["product_id"], "category_id": r["category_id"], "ngo_id": r["ngo_id"],
            "qty": r["qty"], "weight_kg": None if r["unit_weight_kg"] is None else round(r["qty"] * float(r["unit_weight_kg"]), 3),
            "status_final": r["status"], "pickup_by": day(r["pickup_by"]),
            "offer_unit_price": num(r["offer_unit_price"]), "approved_by": r["approved_by"],
            "approved_at": r["approved_at"], "offered_at": r["offered_at"], "responded_at": r["responded_at"],
            "picked_up_at": r["picked_up_at"], "picked_up_qty": r["picked_up_qty"],
            "rejection_reason": r["rejection_reason"], "cancelled_by": r["cancelled_by"],
            "cancelled_at": r["cancelled_at"]}


def donation_events(r):
    """Timestamped lifecycle events (safe when event_at < prediction time).

    Recorded timestamps: approved_at (OFFERED), responded_at (ACCEPTED or REJECTED),
    picked_up_at, cancelled_at. The moment a match is created (PENDING_APPROVAL)
    is not recorded in the source, so no 'matched' event is emitted. EXPIRED has
    no timestamp; its event time follows the generator rule 06:00 on pickup_by+1
    and is marked timestamp_source='rule'. reservation_delta is the change in
    the batch's reserved quantity caused by the event.
    """
    did, qty, status = r["donation_id"], r["qty"], r["status"]
    approved = r["approved_at"] is not None
    base = {"donation_id": did, "batch_id": r["batch_id"], "product_id": r["product_id"], "ngo_id": r["ngo_id"]}
    events = []

    def add(kind, at, delta, source="recorded"):
        events.append({"_id": _id(did, kind), **base, "event_type": kind, "event_at": at,
                       "timestamp_source": source, "reservation_delta": delta})
    if approved:
        add("APPROVED_OFFERED", r["approved_at"], qty)
    if r["responded_at"] is not None:
        add("REJECTED" if status == "REJECTED" else "ACCEPTED", r["responded_at"],
            -qty if status == "REJECTED" else 0)
    if status == "PICKED_UP":
        add("PICKED_UP", r["picked_up_at"], -qty)
    if status == "CANCELLED":
        add("CANCELLED", r["cancelled_at"], -qty if approved else 0)
    if status == "EXPIRED":
        add("EXPIRED", datetime.combine(r["pickup_by"] + timedelta(days=1), EXPIRY_RELEASE_TIME),
            -qty if approved else 0, source="rule")
    return events


# ---------------------------------------------------------------- daily
def demand_observed(r):
    """What the store observed, split by WHEN each value becomes known.

    opening.*  known at 09:00 of `date` (store opening: stock and prices after markdowns)
    closing.*  known at 21:00 of `date` (end of trading). Never use closing values of
               day D to predict demand of day D. On stockout days closing.fulfilled_qty
               is censored: it is NOT the demand (see demand_ground_truth).
    """
    d = r["sim_date"]
    return {"_id": _id(r["product_id"], d), "product_id": r["product_id"], "date": day(d),
            "opening": {"known_at": datetime.combine(d, OPENING_TIME), "timestamp_source": "rule",
                        "available_at_open": r["available_at_open"], "price_at_open": num(r["price_at_open"]),
                        "list_price_at_open": num(r["list_price_at_open"])},
            "closing": {"known_at": datetime.combine(d, CLOSING_TIME), "timestamp_source": "rule",
                        "fulfilled_qty": r["fulfilled_qty"], "stockout": flag(r["stockout"]),
                        "sales_censored": flag(r["stockout"]), "transactions": r["transactions"]}}


def demand_truth(r):
    """Simulation ground truth (evaluation target only; never a model input)."""
    return {"_id": _id(r["product_id"], r["sim_date"]), "product_id": r["product_id"], "date": day(r["sim_date"]),
            "latent_demand": r["latent_demand"], "unmet_demand": r["unmet_demand"]}


def snapshot(r):
    """08:55 batch state; risk_score kept separately as the 07:45 value."""
    return {"_id": _id(r["batch_id"], r["snapshot_date"]), "batch_id": r["batch_id"],
            "product_id": r["product_id"], "snapshot_date": day(r["snapshot_date"]),
            "state_at": r["snapshot_at"],
            "state": {"received_date": day(r["received_date"]), "expiry_date": day(r["expiry_date"]),
                      "age_days": r["age_days"], "days_to_expiry": r["days_to_expiry"],
                      "qty_received": r["qty_received"], "qty_sold_to_date": r["qty_sold_to_date"],
                      "qty_donated_to_date": r["qty_donated_to_date"], "qty_remaining": r["qty_remaining"],
                      "qty_reserved": r["qty_reserved"], "qty_available": r["qty_available"],
                      "original_price": num(r["original_price"]), "current_price": num(r["current_price"]),
                      "status": r["status"]},
            "risk": {"score": num(r["risk_score"]),
                     "known_at": datetime.combine(r["snapshot_date"], RISK_TIME),
                     "timestamp_source": "rule",
                     "basis": "07:45 daily update of snapshot_date (or earlier if the batch was not "
                              "sellable at 07:45); not recomputed at state_at"}}


# ---------------------------------------------------------------- derived analytics
def ngo_analytics(donations):
    """Per-NGO aggregates over the FULL donation history (analytics, not features)."""
    out = {}
    for d in donations:
        a = out.setdefault(d["ngo_id"], {"_id": d["ngo_id"], "ngo_id": d["ngo_id"], "donations": 0,
                                         "by_final_status": {}, "units_offered": 0, "units_picked_up": 0,
                                         "kg_picked_up": 0.0, "batches": set()})
        a["donations"] += 1
        a["by_final_status"][d["status_final"]] = a["by_final_status"].get(d["status_final"], 0) + 1
        if d["approved_at"] is not None:
            a["units_offered"] += d["qty"]
        if d["status_final"] == "PICKED_UP":
            a["units_picked_up"] += d["picked_up_qty"]
            if d["weight_kg"] is None or a["kg_picked_up"] is None:
                a["kg_picked_up"] = None          # unknown weight: never treated as 0 kg
            else:
                a["kg_picked_up"] = round(a["kg_picked_up"] + d["weight_kg"], 3)
        a["batches"].add(d["batch_id"])
    for a in out.values():
        a["distinct_batches"] = len(a.pop("batches"))
    return [out[k] for k in sorted(out)]
