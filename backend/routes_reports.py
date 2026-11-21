"""Reporting endpoints (MySQL is the source of truth).

Waste, impact, expiring-soon and low-stock reports live in routes.py on
top of the existing views. MongoDB holds only seeded analytics copies and
future ML outputs, so no report here reads from it.
"""

from flask import Blueprint, jsonify, request

from auth import MANAGER, STAFF, roles
from db_utils import ApiError, fetch_all, query_date

reports_api = Blueprint("reports_api", __name__, url_prefix="/api/reports")

# group_by -> (key columns, GROUP BY expression); fixed SQL fragments only.
SALES_GROUPS = {
    "day": ("DATE(s.sale_date) AS sale_day", "DATE(s.sale_date)"),
    "product": ("b.product_id, p.name AS product_name", "b.product_id, p.name"),
    "category": ("c.category_id, c.name AS category_name", "c.category_id, c.name"),
    "channel": ("s.channel", "s.channel"),
}


def number(value):
    return float(value) if value is not None else 0.0


@reports_api.get("/sales")
@roles(MANAGER)
def sales_report():
    """Sales analytics. ?group_by=day|product|category|channel, ?date_from=, ?date_to=."""
    group_by = (request.args.get("group_by") or "day").lower()
    if group_by not in SALES_GROUPS:
        raise ApiError(400, f"group_by must be one of: {', '.join(SALES_GROUPS)}")
    date_from = query_date("date_from")
    date_to = query_date("date_to")
    if date_from and date_to and date_from > date_to:
        raise ApiError(400, "date_from must be on or before date_to")

    where, params = ["1 = 1"], {}
    if date_from is not None:
        where.append("s.sale_date >= :date_from")
        params["date_from"] = date_from
    if date_to is not None:
        where.append("s.sale_date < DATE_ADD(:date_to, INTERVAL 1 DAY)")
        params["date_to"] = date_to

    keys, group = SALES_GROUPS[group_by]
    rows = fetch_all(f"""
        SELECT
            {keys},
            COUNT(DISTINCT s.sale_id) AS transactions,
            CAST(SUM(s.qty) AS SIGNED) AS units_sold,
            ROUND(SUM(s.qty * s.unit_price), 2) AS revenue,
            ROUND(SUM(s.qty * b.original_price) - SUM(s.qty * s.unit_price), 2) AS markdown_amount,
            ROUND(SUM(s.qty * (s.unit_price - p.unit_cost)), 2) AS gross_margin
        FROM sale s
        JOIN inventory_batch b ON b.batch_id = s.batch_id
        JOIN product p ON p.product_id = b.product_id
        JOIN category c ON c.category_id = p.category_id
        WHERE {" AND ".join(where)}
        GROUP BY {group}
        ORDER BY {group}
    """, **params)
    # A transaction (sale_id) has one product, category, channel and day,
    # so summing per-group transaction counts gives the distinct total.
    summary = {
        "transactions": sum(r["transactions"] for r in rows),
        "units_sold": sum(r["units_sold"] for r in rows),
        "revenue": round(sum(number(r["revenue"]) for r in rows), 2),
    }
    return jsonify({"data": rows, "count": len(rows), "group_by": group_by, "summary": summary})


@reports_api.get("/donations")
@roles(MANAGER)
def donations_report():
    """Donation counts and quantities by status and by NGO."""
    by_status = fetch_all("""
        SELECT
            d.status,
            COUNT(*) AS donations,
            CAST(SUM(d.qty) AS SIGNED) AS units,
            CAST(SUM(d.picked_up_qty) AS SIGNED) AS units_picked_up,
            ROUND(COALESCE(SUM(d.qty * p.unit_weight_kg), 0), 3) AS weight_kg
        FROM donation d
        JOIN inventory_batch b ON b.batch_id = d.batch_id
        JOIN product p ON p.product_id = b.product_id
        GROUP BY d.status
        ORDER BY d.status
    """)
    by_ngo = fetch_all("""
        SELECT
            n.ngo_id,
            n.name AS ngo_name,
            COUNT(d.donation_id) AS donations,
            CAST(COALESCE(SUM(d.status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')), 0) AS SIGNED) AS open_donations,
            CAST(COALESCE(SUM(d.status = 'PICKED_UP'), 0) AS SIGNED) AS completed_donations,
            CAST(COALESCE(SUM(CASE WHEN d.status = 'PICKED_UP' THEN d.picked_up_qty END), 0) AS SIGNED) AS units_donated
        FROM ngo n
        LEFT JOIN donation d ON d.ngo_id = n.ngo_id
        GROUP BY n.ngo_id, n.name
        HAVING donations > 0
        ORDER BY n.ngo_id
    """)
    summary = {
        "donations": sum(r["donations"] for r in by_status),
        "units_picked_up": sum(r["units_picked_up"] for r in by_status),
        "open_donations": sum(r["donations"] for r in by_status
                              if r["status"] in ("PENDING_APPROVAL", "OFFERED", "ACCEPTED")),
    }
    return jsonify({"data": {"by_status": by_status, "by_ngo": by_ngo, "summary": summary}})


@reports_api.get("/inventory-summary")
@roles(MANAGER, STAFF)
def inventory_summary():
    """Stock on hand per category (batches with remaining stock)."""
    rows = fetch_all("""
        SELECT
            c.category_id,
            c.name AS category_name,
            COUNT(*) AS batches,
            CAST(SUM(b.qty_remaining) AS SIGNED) AS units_remaining,
            CAST(SUM(b.qty_reserved) AS SIGNED) AS units_reserved,
            CAST(SUM(CASE WHEN b.status IN ('ACTIVE', 'LOW_STOCK')
                           AND (b.expiry_date IS NULL OR b.expiry_date >= CURDATE())
                          THEN b.qty_remaining - b.qty_reserved ELSE 0 END) AS SIGNED) AS units_available,
            CAST(SUM(CASE WHEN b.expiry_date BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 7 DAY)
                          THEN b.qty_remaining ELSE 0 END) AS SIGNED) AS units_expiring_7d,
            CAST(SUM(CASE WHEN b.expiry_date < CURDATE()
                          THEN b.qty_remaining ELSE 0 END) AS SIGNED) AS units_expired,
            ROUND(SUM(b.qty_remaining * b.current_price), 2) AS retail_value,
            ROUND(SUM(b.qty_remaining * p.unit_cost), 2) AS cost_value
        FROM inventory_batch b
        JOIN product p ON p.product_id = b.product_id
        JOIN category c ON c.category_id = p.category_id
        WHERE b.qty_remaining > 0
        GROUP BY c.category_id, c.name
        ORDER BY c.category_id
    """)
    totals = {key: (round(sum(number(r[key]) for r in rows), 2) if key.endswith("value")
                    else sum(r[key] for r in rows))
              for key in ("batches", "units_remaining", "units_reserved", "units_available",
                          "units_expiring_7d", "units_expired", "retail_value", "cost_value")}
    return jsonify({"data": rows, "count": len(rows), "summary": totals})
