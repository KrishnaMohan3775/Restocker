"""Markdown endpoints. Price rules live only in sp_apply_markdowns."""

from flask import Blueprint, jsonify, request

from auth import MANAGER, STAFF, roles
from db_utils import ApiError, call_procedure, fetch_one, paginate, query_int, require_found

markdown_api = Blueprint("markdown_api", __name__, url_prefix="/api")

PRICE_SELECT = """
    SELECT
        b.batch_id,
        b.product_id,
        p.name AS product_name,
        b.original_price,
        b.current_price,
        CASE WHEN b.original_price > 0
             THEN ROUND((b.original_price - b.current_price) / b.original_price * 100, 2)
             ELSE 0 END AS discount_percent,
        b.expiry_date,
        DATEDIFF(b.expiry_date, CURDATE()) AS days_to_expiry,
        b.risk_score,
        b.status,
        b.qty_remaining - b.qty_reserved AS qty_available
    FROM inventory_batch b
    JOIN product p ON p.product_id = b.product_id
"""

HISTORY_SELECT = """
    SELECT
        pc.change_id,
        pc.batch_id,
        b.product_id,
        p.name AS product_name,
        pc.old_price,
        pc.new_price,
        pc.discount_percent,
        pc.changed_at,
        pc.reason
    FROM price_change pc
    JOIN inventory_batch b ON b.batch_id = pc.batch_id
    JOIN product p ON p.product_id = b.product_id
"""


def query_bool(name):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    value = raw.lower()
    if value in ("true", "1", "yes"):
        return True
    if value in ("false", "0", "no"):
        return False
    raise ApiError(400, f"{name} must be true or false")


@markdown_api.post("/markdowns/run")
@roles(MANAGER)
def run_markdowns():
    """Apply the database markdown rules (sp_apply_markdowns).

    Prices are recomputed from original_price (never compounded); batches
    with reserved stock or an open donation are skipped by the procedure.
    """
    _, affected = call_procedure("sp_apply_markdowns")
    return jsonify({"data": {"batches_marked_down": max(affected, 0)}})


@markdown_api.get("/prices")
@roles(MANAGER, STAFF)
def list_prices():
    """Current prices of sellable batches (?product_id=, ?discounted=true|false)."""
    where = ["b.status IN ('ACTIVE', 'LOW_STOCK')",
             "b.qty_remaining > 0",
             "(b.expiry_date IS NULL OR b.expiry_date >= CURDATE())"]
    params = {}
    product_id = query_int("product_id", minimum=1)
    discounted = query_bool("discounted")
    if product_id is not None:
        where.append("b.product_id = :product_id")
        params["product_id"] = product_id
    if discounted is True:
        where.append("b.current_price < b.original_price")
    elif discounted is False:
        where.append("b.current_price >= b.original_price")
    return paginate(PRICE_SELECT + " WHERE " + " AND ".join(where), "b.batch_id", params)


@markdown_api.get("/price-changes")
@roles(MANAGER, STAFF)
def list_price_changes():
    where, params = ["1 = 1"], {}
    batch_id = query_int("batch_id", minimum=1)
    product_id = query_int("product_id", minimum=1)
    if batch_id is not None:
        where.append("pc.batch_id = :batch_id")
        params["batch_id"] = batch_id
    if product_id is not None:
        where.append("b.product_id = :product_id")
        params["product_id"] = product_id
    return paginate(HISTORY_SELECT + " WHERE " + " AND ".join(where),
                    "pc.changed_at DESC, pc.change_id DESC", params)


@markdown_api.get("/batches/<int:batch_id>/price-history")
@roles(MANAGER, STAFF)
def batch_price_history(batch_id):
    require_found(fetch_one("SELECT batch_id FROM inventory_batch WHERE batch_id = :b", b=batch_id),
                  f"Batch {batch_id} not found")
    return paginate(HISTORY_SELECT + " WHERE pc.batch_id = :batch_id",
                    "pc.changed_at DESC, pc.change_id DESC", {"batch_id": batch_id})
