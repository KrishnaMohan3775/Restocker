"""
Read-only REST endpoints over the existing restocker schema and views.
Every query here is a SELECT; nothing writes to the database.
"""

from flask import Blueprint, abort, current_app, jsonify
from sqlalchemy import text

import extensions
from extensions import db

api = Blueprint("api", __name__, url_prefix="/api")


def fetch_all(sql, **params):
    result = db.session.execute(text(sql), params)
    return [dict(row) for row in result.mappings()]


def fetch_one(sql, **params):
    row = db.session.execute(text(sql), params).mappings().first()
    return dict(row) if row else None


def list_response(rows):
    return jsonify({"data": rows, "count": len(rows)})


# ---------------------------------------------------------------
# Health
# ---------------------------------------------------------------

@api.get("/health")
def health():
    status = {"mysql": "ok", "mongodb": "ok"}

    try:
        db.session.execute(text("SELECT 1"))
    except Exception as error:
        current_app.logger.error("MySQL health check failed: %s", error)
        db.session.rollback()
        status["mysql"] = "error"

    try:
        extensions.mongo_client.admin.command("ping")
    except Exception as error:
        current_app.logger.error("MongoDB health check failed: %s", error)
        status["mongodb"] = "error"

    healthy = all(value == "ok" for value in status.values())
    return jsonify({"data": status}), 200 if healthy else 503


# ---------------------------------------------------------------
# Master data
# ---------------------------------------------------------------

@api.get("/categories")
def list_categories():
    return list_response(fetch_all("""
        SELECT category_id, name, is_perishable, shelf_life_days
        FROM category
        ORDER BY category_id
    """))


@api.get("/suppliers")
def list_suppliers():
    return list_response(fetch_all("""
        SELECT supplier_id, name, lead_time_days
        FROM supplier
        ORDER BY supplier_id
    """))


PRODUCT_SELECT = """
    SELECT
        p.product_id,
        p.name,
        p.base_price,
        p.unit_cost,
        p.reorder_level,
        p.category_id,
        c.name AS category_name,
        p.supplier_id,
        s.name AS supplier_name
    FROM product p
    JOIN category c ON c.category_id = p.category_id
    JOIN supplier s ON s.supplier_id = p.supplier_id
"""


@api.get("/products")
def list_products():
    return list_response(fetch_all(PRODUCT_SELECT + " ORDER BY p.product_id"))


@api.get("/products/<int:product_id>")
def get_product(product_id):
    row = fetch_one(
        PRODUCT_SELECT + " WHERE p.product_id = :product_id",
        product_id=product_id,
    )
    if row is None:
        abort(404, f"Product {product_id} not found")
    return jsonify({"data": row})


# ---------------------------------------------------------------
# Inventory batches
# ---------------------------------------------------------------

BATCH_SELECT = """
    SELECT
        b.batch_id,
        b.product_id,
        p.name AS product_name,
        b.qty_received,
        b.qty_remaining,
        b.received_date,
        b.expiry_date,
        b.current_price,
        b.risk_score,
        b.status
    FROM inventory_batch b
    JOIN product p ON p.product_id = b.product_id
"""


@api.get("/batches")
def list_batches():
    return list_response(fetch_all(BATCH_SELECT + " ORDER BY b.batch_id"))


@api.get("/batches/<int:batch_id>")
def get_batch(batch_id):
    row = fetch_one(
        BATCH_SELECT + " WHERE b.batch_id = :batch_id",
        batch_id=batch_id,
    )
    if row is None:
        abort(404, f"Batch {batch_id} not found")
    return jsonify({"data": row})


# ---------------------------------------------------------------
# Reports (existing SQL views)
# ---------------------------------------------------------------

@api.get("/reports/expiring-soon")
def report_expiring_soon():
    return list_response(fetch_all("""
        SELECT batch_id, product_id, product_name, category_name,
               qty_remaining, expiry_date, days_to_expiry,
               current_price, risk_score, status
        FROM v_expiring_soon
        ORDER BY days_to_expiry, batch_id
    """))


@api.get("/reports/low-stock")
def report_low_stock():
    return list_response(fetch_all("""
        SELECT product_id, product_name, category_name,
               reorder_level, total_available_stock
        FROM v_low_stock
        ORDER BY total_available_stock, product_id
    """))


@api.get("/reports/waste")
def report_waste():
    return list_response(fetch_all("""
        SELECT batch_id, product_id, product_name, category_name,
               qty_received, wasted_quantity, received_date,
               expiry_date, current_price, estimated_waste_value
        FROM v_waste
        ORDER BY expiry_date, batch_id
    """))


@api.get("/reports/impact")
def report_impact():
    # v_impact is a single row of scalar subqueries -> return an object.
    row = fetch_one("""
        SELECT total_units_donated, completed_donations,
               total_expired_units, expired_batches
        FROM v_impact
    """)
    return jsonify({"data": row})
