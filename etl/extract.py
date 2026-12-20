"""Extraction from the synthetic MySQL source (strictly read-only).

All reads run in ONE read-only transaction with a consistent snapshot, so
every table is extracted from the same instant (and the source cannot be
modified through this connection). Large tables are streamed with an
unbuffered cursor in batches.

The analytics views (v_expiring_soon, v_low_stock, v_waste, v_impact) are NOT
extracted: they are computed against the real CURDATE() and are meaningless
for a simulated history. Their information is available point-in-time from
the base tables below.
"""

import hashlib
import json

import pymysql

from settings import BATCH_SIZE, SafetyError, check_source, mysql_url

# name -> (SQL, primary-key description). Explicit columns, deterministic order.
QUERIES = {
    "categories": ("SELECT category_id, name, is_perishable, shelf_life_days FROM category ORDER BY category_id", "category_id"),
    "suppliers": ("SELECT supplier_id, name, lead_time_days FROM supplier ORDER BY supplier_id", "supplier_id"),
    "products": ("""SELECT p.product_id, p.name, p.base_price, p.unit_cost, p.reorder_level, p.category_id,
                           c.name AS category_name, c.is_perishable, c.shelf_life_days,
                           p.supplier_id, s.name AS supplier_name, s.lead_time_days, p.unit_weight_kg
                    FROM product p JOIN category c ON c.category_id = p.category_id
                    JOIN supplier s ON s.supplier_id = p.supplier_id ORDER BY p.product_id""", "product_id"),
    "ngos": ("""SELECT ngo_id, name, capacity_kg_per_day, lat, lng, accepts_categories, is_verified
                FROM ngo ORDER BY ngo_id""", "ngo_id"),
    "list_price_history": ("""SELECT product_id, effective_date, base_price FROM synthetic_base_price_history
                              ORDER BY product_id, effective_date""", "product_id, effective_date"),
    "batches": ("""SELECT b.batch_id, b.product_id, p.category_id, c.is_perishable, b.received_date, b.expiry_date,
                          b.qty_received, b.original_price,
                          b.qty_remaining, b.qty_reserved, b.current_price, b.risk_score, b.status
                   FROM inventory_batch b JOIN product p ON p.product_id = b.product_id
                   JOIN category c ON c.category_id = p.category_id ORDER BY b.batch_id""", "batch_id"),
    "sales_lines": ("""SELECT s.sale_line_id, CAST(s.sale_id AS CHAR) AS sale_id, s.batch_id, b.product_id,
                              s.sale_date, s.channel, s.qty, s.unit_price, s.discount
                       FROM sale s JOIN inventory_batch b ON b.batch_id = s.batch_id
                       ORDER BY s.sale_line_id""", "sale_line_id"),
    "price_changes": ("""SELECT pc.change_id, pc.batch_id, b.product_id, pc.old_price, pc.new_price,
                                pc.discount_percent, pc.changed_at, pc.reason
                         FROM price_change pc JOIN inventory_batch b ON b.batch_id = pc.batch_id
                         ORDER BY pc.change_id""", "change_id"),
    "donations": ("""SELECT d.donation_id, d.batch_id, b.product_id, p.category_id, d.ngo_id, d.qty, d.status,
                            d.offered_at, d.pickup_by, d.offer_unit_price, d.approved_by, d.approved_at,
                            d.responded_at, d.picked_up_at, d.picked_up_qty, d.rejection_reason,
                            d.cancelled_by, d.cancelled_at, p.unit_weight_kg
                     FROM donation d JOIN inventory_batch b ON b.batch_id = d.batch_id
                     JOIN product p ON p.product_id = b.product_id ORDER BY d.donation_id""", "donation_id"),
    "daily_demand": ("""SELECT product_id, sim_date, latent_demand, fulfilled_qty, unmet_demand, available_at_open,
                               stockout, price_at_open, list_price_at_open, transactions
                        FROM synthetic_daily_demand ORDER BY product_id, sim_date""", "product_id, sim_date"),
    "snapshots": ("""SELECT snapshot_date, batch_id, product_id, snapshot_at, received_date, expiry_date, age_days,
                            days_to_expiry, qty_received, qty_sold_to_date, qty_donated_to_date, qty_remaining,
                            qty_reserved, qty_available, original_price, current_price, risk_score, status
                     FROM synthetic_batch_daily_snapshot ORDER BY batch_id, snapshot_date""", "batch_id, snapshot_date"),
    "outcomes": ("""SELECT batch_id, product_id, category_id, is_perishable, received_date, expiry_date, qty_received,
                           qty_sold, qty_donated, qty_expired_unsold, qty_remaining_end, qty_reserved_end, qty_not_sold,
                           outcome, outcome_date, is_final, unsold_qty, unsold_fraction, unsold_risk_label,
                           waste_fraction, waste_label
                    FROM synthetic_batch_outcome ORDER BY batch_id""", "batch_id"),
}

# Source tables whose row counts must match a 1:1 extraction.
SOURCE_TABLE_OF = {"categories": "category", "suppliers": "supplier", "products": "product", "ngos": "ngo",
                   "list_price_history": "synthetic_base_price_history", "batches": "inventory_batch",
                   "sales_lines": "sale", "price_changes": "price_change", "donations": "donation",
                   "daily_demand": "synthetic_daily_demand", "snapshots": "synthetic_batch_daily_snapshot",
                   "outcomes": "synthetic_batch_outcome"}


class SourceReader:
    """Read-only, consistent-snapshot reader for one synthetic MySQL database."""

    def __init__(self, name):
        self.name = check_source(name)
        url = mysql_url()
        self.conn = pymysql.connect(host=url.host or "localhost", port=url.port or 3306, user=url.username,
                                    password=url.password or "", database=name, charset="utf8mb4",
                                    autocommit=False)
        cur = self.conn.cursor()
        cur.execute("SELECT DATABASE()")
        if cur.fetchone()[0] != name:
            raise SafetyError("MySQL connection not bound to the source database")
        cur.execute("SET SESSION time_zone = '+00:00'")
        cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        cur.close()

    def rows(self, sql):
        cur = self.conn.cursor(pymysql.cursors.DictCursor)
        cur.execute(sql)
        out = cur.fetchall()
        cur.close()
        return out

    def stream(self, dataset):
        """Yield rows of a dataset in batches (unbuffered cursor)."""
        sql, _pk = QUERIES[dataset]
        cur = self.conn.cursor(pymysql.cursors.SSDictCursor)
        try:
            cur.execute(sql)
            while True:
                batch = cur.fetchmany(BATCH_SIZE)
                if not batch:
                    break
                yield batch
        finally:
            cur.close()

    def generator_meta(self):
        rows = self.rows("""SELECT generator, generator_version, status, seed, start_date, end_date, days,
                                   config_hash, content_hash FROM synthetic_generation_meta WHERE meta_id = 1""")
        if not rows or rows[0]["status"] != "COMPLETE":
            raise SafetyError(f"source {self.name} is not a COMPLETE generator-owned synthetic database")
        meta = rows[0]
        meta["start_date"], meta["end_date"] = str(meta["start_date"]), str(meta["end_date"])
        return meta

    def table_counts(self):
        return {ds: self.rows(f"SELECT COUNT(*) AS n FROM `{t}`")[0]["n"] for ds, t in SOURCE_TABLE_OF.items()}

    def fingerprint(self):
        """Definitions + CHECKSUM of every base table (read-only), for preservation checks."""
        parts = {}
        for (t,) in [(r["TABLE_NAME"],) for r in self.rows(
                "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_TYPE = 'BASE TABLE' ORDER BY 1")]:
            parts[t] = [self.rows(f"SELECT COUNT(*) AS n FROM `{t}`")[0]["n"]]
            cur = self.conn.cursor()
            cur.execute(f"CHECKSUM TABLE `{t}` EXTENDED")
            parts[t].append(cur.fetchone()[1])
            cur.close()
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()

    def close(self):
        try:
            self.conn.rollback()
        finally:
            self.conn.close()
