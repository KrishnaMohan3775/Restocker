"""Schema build, master data and synthetic-only tables."""

import json
import re

BUILD_FILES = ["db/schema.sql", "seed/seed_master_data.sql", "db/views.sql",
               "db/procedures.sql", "db/triggers.sql", "db/events.sql"]

PERISHABLE_CATEGORIES = ("Dairy", "Bakery", "Fresh Produce", "Frozen Foods")

# Ownership marker: created together with the database (generate.py), before
# any other object, so a failed build always leaves a marked database.
META_DDL = """CREATE TABLE `{db}`.synthetic_generation_meta (
    meta_id INT PRIMARY KEY,
    generator VARCHAR(64) NOT NULL,
    generator_version VARCHAR(16) NOT NULL,
    config_json TEXT NOT NULL,
    config_hash CHAR(64) NOT NULL,
    seed BIGINT NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    days INT NOT NULL,
    status VARCHAR(16) NOT NULL,
    started_at_utc DATETIME NOT NULL,
    finished_at_utc DATETIME NULL,
    record_counts TEXT NULL,
    validation TEXT NULL,
    content_hash CHAR(64) NULL,
    operational_fingerprint_before CHAR(64) NULL,
    operational_fingerprint_after CHAR(64) NULL,
    error TEXT NULL,
    source_fingerprint CHAR(64) NULL COMMENT 'provenance.source_fingerprint() at run start',
    source_fingerprint_end CHAR(64) NULL COMMENT 'recomputed at run end; must equal source_fingerprint',
    source_files TEXT NULL COMMENT 'JSON list of fingerprinted repo-relative files'
) ENGINE=InnoDB"""

SYNTHETIC_TABLES = [
    # Latent demand vs fulfilled sales per product-day (stockouts recorded).
    """CREATE TABLE synthetic_daily_demand (
        product_id INT NOT NULL,
        sim_date DATE NOT NULL,
        latent_demand INT NOT NULL,
        fulfilled_qty INT NOT NULL,
        unmet_demand INT NOT NULL,
        available_at_open INT NOT NULL,
        stockout TINYINT(1) NOT NULL,
        price_at_open DECIMAL(10,2) NULL,
        list_price_at_open DECIMAL(10,2) NULL,
        transactions INT NOT NULL,
        PRIMARY KEY (product_id, sim_date),
        CONSTRAINT fk_syn_demand_product FOREIGN KEY (product_id) REFERENCES product(product_id),
        CONSTRAINT chk_syn_demand CHECK (fulfilled_qty >= 0 AND fulfilled_qty <= latent_demand
                                         AND unmet_demand = latent_demand - fulfilled_qty
                                         AND fulfilled_qty <= available_at_open)
    ) ENGINE=InnoDB""",
    # List (base) price history per product: the "normal" price changes.
    """CREATE TABLE synthetic_base_price_history (
        product_id INT NOT NULL,
        effective_date DATE NOT NULL,
        base_price DECIMAL(10,2) NOT NULL,
        PRIMARY KEY (product_id, effective_date),
        CONSTRAINT fk_syn_price_product FOREIGN KEY (product_id) REFERENCES product(product_id)
    ) ENGINE=InnoDB""",
    # Point-in-time batch state, captured every day at 08:55 (after deliveries,
    # markdowns and pickups, before sales) for every batch with stock that is
    # not expired / depleted. Everything here was known at snapshot_at.
    # TIMING: quantities, prices and status are the 08:55 state; risk_score is
    # the value computed at 07:45 (not recomputed at 08:55). Reservations
    # released by 08:15 NGO rejections can make risk_score describe an earlier
    # stock state than the quantities, and fully reserved batches keep the
    # previous risk_score (the 07:45 update skips non-sellable batches).
    """CREATE TABLE synthetic_batch_daily_snapshot (
        snapshot_date DATE NOT NULL,
        batch_id INT NOT NULL,
        product_id INT NOT NULL,
        snapshot_at DATETIME NOT NULL,
        received_date DATE NOT NULL,
        expiry_date DATE NULL,
        age_days INT NOT NULL,
        days_to_expiry INT NULL,
        qty_received INT NOT NULL,
        qty_sold_to_date INT NOT NULL,
        qty_donated_to_date INT NOT NULL,
        qty_remaining INT NOT NULL,
        qty_reserved INT NOT NULL,
        qty_available INT NOT NULL,
        original_price DECIMAL(10,2) NOT NULL,
        current_price DECIMAL(10,2) NOT NULL,
        risk_score DECIMAL(5,4) NOT NULL COMMENT 'computed at 07:45 of snapshot_date, not at snapshot_at (08:55)',
        status VARCHAR(30) NOT NULL,
        PRIMARY KEY (snapshot_date, batch_id),
        INDEX idx_syn_snapshot_batch (batch_id, snapshot_date),
        CONSTRAINT fk_syn_snapshot_batch FOREIGN KEY (batch_id) REFERENCES inventory_batch(batch_id),
        CONSTRAINT chk_syn_snapshot_qty CHECK (
            qty_received = qty_sold_to_date + qty_donated_to_date + qty_remaining
            AND qty_available = qty_remaining - qty_reserved
            AND qty_reserved BETWEEN 0 AND qty_remaining)
    ) ENGINE=InnoDB""",
    # Final outcome of each batch, derived only from recorded transactions.
    """CREATE TABLE synthetic_batch_outcome (
        batch_id INT PRIMARY KEY,
        product_id INT NOT NULL,
        category_id INT NOT NULL,
        is_perishable TINYINT(1) NOT NULL,
        received_date DATE NOT NULL,
        expiry_date DATE NULL,
        qty_received INT NOT NULL,
        qty_sold INT NOT NULL,
        qty_donated INT NOT NULL,
        qty_expired_unsold INT NOT NULL,
        qty_remaining_end INT NOT NULL,
        qty_reserved_end INT NOT NULL,
        qty_not_sold INT NOT NULL,
        outcome VARCHAR(30) NOT NULL,
        outcome_date DATE NULL,
        is_final TINYINT(1) NOT NULL,
        unsold_qty INT NULL,
        unsold_fraction DECIMAL(6,4) NULL,
        unsold_risk_label TINYINT(1) NULL,
        waste_fraction DECIMAL(6,4) NULL,
        waste_label TINYINT(1) NULL,
        CONSTRAINT fk_syn_outcome_batch FOREIGN KEY (batch_id) REFERENCES inventory_batch(batch_id),
        CONSTRAINT chk_syn_outcome_reconcile CHECK (
            qty_received = qty_sold + qty_donated + qty_expired_unsold + qty_remaining_end
            AND qty_not_sold = qty_received - qty_sold
            AND qty_reserved_end BETWEEN 0 AND qty_remaining_end)
    ) ENGINE=InnoDB""",
]


def build_schema(db):
    counts = {rel: db.run_file(rel) for rel in BUILD_FILES}
    # The real-time scheduler must never touch simulated data.
    db.q("ALTER EVENT ev_daily_expiry_check DISABLE")
    for ddl in SYNTHETIC_TABLES:
        db.q(ddl)
    return counts


def unit_weight_kg(name):
    """Pack weight from the product name (synthetic master data)."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*(kg|g|ml|l|pcs)\b", name, re.I)
    if not m:
        return 0.5
    value, unit = float(m.group(1)), m.group(2).lower()
    return {"kg": value, "g": value / 1000, "ml": value / 1000, "l": value, "pcs": 0.08 * value}[unit]


def prepare_master_data(db, cfg):
    """Products 1-30 from the seed file (no test/demo records), weights, NGOs.

    NGOs (v1.1): most specialise in 1-3 perishable categories (10% accept
    all), with capacities of 8-45 kg/day. sp_match_donations picks the
    highest-capacity eligible NGO with free capacity on the pickup date, so
    specialisation and binding capacities spread offers across NGOs.
    """
    unexpected = db.q("SELECT COUNT(*) FROM product WHERE product_id NOT BETWEEN 1 AND 30 "
                      "OR name LIKE '%%[TEST]%%' OR name LIKE '%%[DEMO]%%'")[0][0]
    if unexpected:
        raise RuntimeError("seed master data contains non-catalogue or test/demo products")
    for product_id, name in db.q("SELECT product_id, name FROM product ORDER BY product_id"):
        db.q("UPDATE product SET unit_weight_kg = %s WHERE product_id = %s",
             (round(unit_weight_kg(name), 3), product_id))

    rng = cfg.rng("ngos")
    kinds = ["Community Food Bank", "Shelter Kitchen", "Meal Programme", "Relief Pantry",
             "Children's Home", "Elder Care Kitchen", "Youth Hostel", "Night Shelter"]
    rows = []
    for i in range(1, cfg.ngo_count + 1):
        if rng.random() < 0.1:
            accepts = None                                      # accepts every category
        else:
            accepts = json.dumps(sorted(rng.sample(PERISHABLE_CATEGORIES, rng.randint(1, 3))))
        rows.append((i, f"[SYNTHETIC] {kinds[(i - 1) % len(kinds)]} {i:02d}",
                     round(rng.uniform(8, 45), 2),
                     round(12.90 + rng.uniform(-0.15, 0.15), 7),
                     round(77.55 + rng.uniform(-0.15, 0.15), 7),
                     accepts, 1 if rng.random() < 0.9 else 0))
    db.many("""INSERT INTO ngo (ngo_id, name, capacity_kg_per_day, lat, lng, accepts_categories, is_verified)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""", rows)


def load_products(db, cfg):
    rows = db.q(f"""
        SELECT p.product_id, p.name, p.category_id, c.name, c.is_perishable, c.shelf_life_days,
               s.lead_time_days, p.base_price
        FROM product p
        JOIN category c ON c.category_id = p.category_id
        JOIN supplier s ON s.supplier_id = p.supplier_id
        WHERE p.product_id IN ({', '.join(str(int(x)) for x in cfg.product_ids)})
        ORDER BY p.product_id""")
    return [dict(product_id=r[0], name=r[1], category_id=r[2], category_name=r[3],
                 is_perishable=bool(r[4]), shelf_life_days=r[5], lead_time_days=max(1, r[6]),
                 base_price=r[7]) for r in rows]
