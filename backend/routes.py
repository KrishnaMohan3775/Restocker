"""
Inventory, product and core report endpoints.

Existing GET endpoints keep their response shape ({"data": ..., "count": ...});
new fields are only added. List endpoints accept optional filters and
opt-in pagination (?limit=&offset=; without ?limit all rows are returned).
"""

from datetime import date, timedelta

from flask import Blueprint, current_app, jsonify
from sqlalchemy import text

import extensions
from auth import MANAGER, STAFF, auth_database_name, demo_login_enabled, public, roles
from db_utils import (
    ApiError,
    body_date,
    body_decimal,
    body_int,
    fetch_all,
    fetch_one,
    json_body,
    list_response,
    paginate,
    query_choice,
    query_int,
    require_found,
)
from extensions import db

api = Blueprint("api", __name__, url_prefix="/api")

BATCH_STATUSES = ("ACTIVE", "LOW_STOCK", "EXPIRED", "DEPLETED", "DONATED")


# ---------------------------------------------------------------
# Health
# ---------------------------------------------------------------

@api.get("/health")
@public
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
    status["profile"] = current_app.config.get("PROFILE", "operational")   # additive: which database set is in use
    if status["profile"] == "demo":
        # Phase 6: the demo profile also names the databases actually in use (names only, never
        # credentials), so the E2E suite can refuse to run against anything but a test clone.
        status["database"] = None
        if status["mysql"] == "ok":
            try:
                status["database"] = db.session.execute(text("SELECT DATABASE()")).scalar()
            except Exception:
                db.session.rollback()
        # The auth database the auth module actually uses (same helper as auth.auth_db()), reported
        # only if the server confirms it exists and holds the auth collection; otherwise null.
        # Read-only: list_database_names / list_collection_names (auth_db() would create indexes).
        status["auth_database"] = None
        if status["mongodb"] == "ok":
            try:
                name = auth_database_name()
                if name in extensions.mongo_client.list_database_names() and \
                        "users" in extensions.mongo_client[name].list_collection_names():
                    status["auth_database"] = extensions.mongo_client[name].name
            except Exception as error:
                current_app.logger.warning("auth database check failed: %s", type(error).__name__)
        status["demo_login"] = demo_login_enabled()       # one-click demo sign-in available (demo profile only)
    return jsonify({"data": status}), 200 if healthy else 503


# ---------------------------------------------------------------
# Master data
# ---------------------------------------------------------------

@api.get("/categories")
@roles(MANAGER, STAFF)
def list_categories():
    return list_response(fetch_all("""
        SELECT category_id, name, is_perishable, shelf_life_days
        FROM category
        ORDER BY category_id
    """))


@api.get("/suppliers")
@roles(MANAGER, STAFF)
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
        s.name AS supplier_name,
        p.unit_weight_kg
    FROM product p
    JOIN category c ON c.category_id = p.category_id
    JOIN supplier s ON s.supplier_id = p.supplier_id
"""


@api.get("/products")
@roles(MANAGER, STAFF)
def list_products():
    where, params = ["1 = 1"], {}
    category_id = query_int("category_id", minimum=1)
    supplier_id = query_int("supplier_id", minimum=1)
    if category_id is not None:
        where.append("p.category_id = :category_id")
        params["category_id"] = category_id
    if supplier_id is not None:
        where.append("p.supplier_id = :supplier_id")
        params["supplier_id"] = supplier_id
    return paginate(PRODUCT_SELECT + " WHERE " + " AND ".join(where), "p.product_id", params)


@api.get("/products/<int:product_id>")
@roles(MANAGER, STAFF)
def get_product(product_id):
    row = fetch_one(
        PRODUCT_SELECT + " WHERE p.product_id = :product_id",
        product_id=product_id,
    )
    require_found(row, f"Product {product_id} not found")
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
        b.status,
        b.original_price,
        b.qty_reserved,
        b.qty_remaining - b.qty_reserved AS qty_available
    FROM inventory_batch b
    JOIN product p ON p.product_id = b.product_id
"""


@api.get("/batches")
@roles(MANAGER, STAFF)
def list_batches():
    where, params = ["1 = 1"], {}
    product_id = query_int("product_id", minimum=1)
    status = query_choice("status", BATCH_STATUSES)
    expiring_within = query_int("expiring_within_days", minimum=0, maximum=365)
    if product_id is not None:
        where.append("b.product_id = :product_id")
        params["product_id"] = product_id
    if status is not None:
        where.append("b.status = :status")
        params["status"] = status
    if expiring_within is not None:
        where.append("b.expiry_date BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL :days DAY)")
        params["days"] = expiring_within
    return paginate(BATCH_SELECT + " WHERE " + " AND ".join(where), "b.batch_id", params)


@api.get("/batches/<int:batch_id>")
@roles(MANAGER, STAFF)
def get_batch(batch_id):
    row = fetch_one(
        BATCH_SELECT + " WHERE b.batch_id = :batch_id",
        batch_id=batch_id,
    )
    require_found(row, f"Batch {batch_id} not found")
    return jsonify({"data": row})


@api.post("/batches")
@roles(MANAGER, STAFF)
def create_batch():
    """Receive a new inventory batch.

    Body: product_id, qty_received (required); received_date, expiry_date,
    current_price, risk_score (optional). The batch starts ACTIVE with
    qty_remaining = qty_received, nothing reserved, and original_price =
    the receipt price.
    """
    body = json_body()
    product_id = body_int(body, "product_id", minimum=1)
    qty_received = body_int(body, "qty_received", minimum=1, maximum=1_000_000)
    received_date = body_date(body, "received_date", required=False) or date.today()
    expiry_date = body_date(body, "expiry_date", required=False)
    price = body_decimal(body, "current_price", required=False, minimum=0, maximum=99_999_999)
    risk_score = body_decimal(body, "risk_score", required=False, minimum=0, maximum=1)

    product = fetch_one("""
        SELECT p.base_price, c.is_perishable, c.shelf_life_days
        FROM product p
        JOIN category c ON c.category_id = p.category_id
        WHERE p.product_id = :product_id
    """, product_id=product_id)
    if product is None:
        raise ApiError(400, f"product_id {product_id} does not exist")

    today = date.today()
    if received_date > today:
        raise ApiError(400, "received_date cannot be in the future")
    if expiry_date is None and product["is_perishable"]:
        if not product["shelf_life_days"]:
            raise ApiError(400, "expiry_date is required for perishable products")
        expiry_date = received_date + timedelta(days=product["shelf_life_days"])
    if expiry_date is not None:
        if expiry_date < received_date:
            raise ApiError(400, "expiry_date cannot be before received_date")
        if expiry_date < today:
            raise ApiError(400, "expiry_date cannot be in the past")

    price = product["base_price"] if price is None else price
    result = db.session.execute(text("""
        INSERT INTO inventory_batch (
            product_id, qty_received, qty_remaining, received_date, expiry_date,
            current_price, original_price, risk_score, status, qty_reserved
        ) VALUES (
            :product_id, :qty, :qty, :received_date, :expiry_date,
            :price, :price, :risk_score, 'ACTIVE', 0
        )
    """), {
        "product_id": product_id, "qty": qty_received,
        "received_date": received_date, "expiry_date": expiry_date,
        "price": price, "risk_score": risk_score if risk_score is not None else 0,
    })
    batch_id = result.lastrowid
    db.session.commit()

    row = fetch_one(BATCH_SELECT + " WHERE b.batch_id = :batch_id", batch_id=batch_id)
    return jsonify({"data": row}), 201


# ---------------------------------------------------------------
# Reports (existing SQL views)
# ---------------------------------------------------------------

@api.get("/reports/expiring-soon")
@roles(MANAGER, STAFF)
def report_expiring_soon():
    # v_expiring_soon covers the next 7 days; ?days= narrows it.
    days = query_int("days", minimum=0, maximum=7)
    where = "" if days is None else " WHERE days_to_expiry <= :days"
    return list_response(fetch_all("""
        SELECT batch_id, product_id, product_name, category_name,
               qty_remaining, expiry_date, days_to_expiry,
               current_price, risk_score, status
        FROM v_expiring_soon""" + where + """
        ORDER BY days_to_expiry, batch_id
    """, days=days))


@api.get("/reports/low-stock")
@roles(MANAGER, STAFF)
def report_low_stock():
    return list_response(fetch_all("""
        SELECT product_id, product_name, category_name,
               reorder_level, total_available_stock
        FROM v_low_stock
        ORDER BY total_available_stock, product_id
    """))


@api.get("/reports/waste")
@roles(MANAGER)
def report_waste():
    rows = fetch_all("""
        SELECT batch_id, product_id, product_name, category_name,
               qty_received, wasted_quantity, received_date,
               expiry_date, current_price, estimated_waste_cost
        FROM v_waste
        ORDER BY expiry_date, batch_id
    """)
    body = {
        "data": rows,
        "count": len(rows),
        "summary": {
            "total_wasted_quantity": sum(r["wasted_quantity"] for r in rows),
            "total_estimated_waste_cost": float(sum(r["estimated_waste_cost"] for r in rows)),
        },
    }
    return jsonify(body)


@api.get("/reports/impact")
@roles(MANAGER)
def report_impact():
    # v_impact is a single row of scalar subqueries -> return an object.
    row = fetch_one("""
        SELECT total_units_donated, completed_donations,
               total_expired_units, expired_batches
        FROM v_impact
    """)
    return jsonify({"data": row})
