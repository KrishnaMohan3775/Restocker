"""Sales endpoints. Allocation is done only by sp_place_sale (FEFO)."""

import re

from flask import Blueprint, jsonify

from auth import MANAGER, STAFF, roles
from db_utils import (
    ApiError,
    body_choice,
    body_int,
    call_procedure,
    fetch_all,
    fetch_one,
    json_body,
    paginate,
    query_choice,
    query_date,
    query_int,
)

sales_api = Blueprint("sales_api", __name__, url_prefix="/api")

CHANNELS = ("IN_STORE", "ONLINE")

SALE_SUMMARY_SELECT = """
    SELECT
        CAST(s.sale_id AS CHAR) AS sale_id,
        MIN(s.sale_date) AS sale_date,
        MIN(s.channel) AS channel,
        MIN(b.product_id) AS product_id,
        MIN(p.name) AS product_name,
        CAST(SUM(s.qty) AS SIGNED) AS total_quantity,
        ROUND(SUM(s.qty * s.unit_price), 2) AS total_amount,
        COUNT(*) AS line_count
    FROM sale s
    JOIN inventory_batch b ON b.batch_id = s.batch_id
    JOIN product p ON p.product_id = b.product_id
"""


def sale_detail(sale_id):
    header = fetch_one(SALE_SUMMARY_SELECT + " WHERE s.sale_id = :sale_id GROUP BY s.sale_id",
                       sale_id=sale_id)
    if header is None:
        return None
    header["lines"] = fetch_all("""
        SELECT
            s.sale_line_id,
            s.batch_id,
            b.expiry_date,
            s.qty,
            s.unit_price,
            s.discount,
            ROUND(s.qty * s.unit_price, 2) AS line_total
        FROM sale s
        JOIN inventory_batch b ON b.batch_id = s.batch_id
        WHERE s.sale_id = :sale_id
        ORDER BY s.sale_line_id
    """, sale_id=sale_id)
    return header


def parse_sale_id(raw):
    if not re.fullmatch(r"\d{1,20}", raw):
        raise ApiError(400, "sale_id must be a positive integer")
    return int(raw)


@sales_api.post("/sales")
@roles(MANAGER, STAFF)
def create_sale():
    """Record a manually entered sale.

    Body: product_id, quantity, channel (IN_STORE | ONLINE).
    sp_place_sale allocates FEFO across unreserved stock in one
    transaction; insufficient stock is rejected (409) with no lines.
    """
    body = json_body()
    product_id = body_int(body, "product_id", minimum=1)
    quantity = body_int(body, "quantity", minimum=1, maximum=1_000_000)
    channel = body_choice(body, "channel", CHANNELS)

    if fetch_one("SELECT product_id FROM product WHERE product_id = :p", p=product_id) is None:
        raise ApiError(404, f"Product {product_id} not found")

    rows, _ = call_procedure("sp_place_sale", product_id, quantity, channel)
    sale_id = int(rows[0]["sale_id"])
    return jsonify({"data": sale_detail(sale_id)}), 201


@sales_api.get("/sales")
@roles(MANAGER, STAFF)
def list_sales():
    where, params = ["1 = 1"], {}
    product_id = query_int("product_id", minimum=1)
    channel = query_choice("channel", CHANNELS)
    date_from = query_date("date_from")
    date_to = query_date("date_to")
    if date_from and date_to and date_from > date_to:
        raise ApiError(400, "date_from must be on or before date_to")
    if product_id is not None:
        where.append("b.product_id = :product_id")
        params["product_id"] = product_id
    if channel is not None:
        where.append("s.channel = :channel")
        params["channel"] = channel
    if date_from is not None:
        where.append("s.sale_date >= :date_from")
        params["date_from"] = date_from
    if date_to is not None:
        where.append("s.sale_date < DATE_ADD(:date_to, INTERVAL 1 DAY)")
        params["date_to"] = date_to
    base = SALE_SUMMARY_SELECT + " WHERE " + " AND ".join(where) + " GROUP BY s.sale_id"
    return paginate(base, "sale_date DESC, sale_id DESC", params)


@sales_api.get("/sales/<sale_id>")
@roles(MANAGER, STAFF)
def get_sale(sale_id):
    detail = sale_detail(parse_sale_id(sale_id))
    if detail is None:
        raise ApiError(404, f"Sale {sale_id} not found")
    return jsonify({"data": detail})
