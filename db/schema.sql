-- =====================================================
-- RESTOCKER: EXPIRY-AWARE INVENTORY MANAGEMENT
-- Approved design: 8 entities
-- MySQL 8.0+
--
-- Synchronized with the live `restocker` database on 2026-11-21.
-- Exact live definitions: db/snapshots/live_2026-11-21/
--
-- Portable: no USE statement. Select the target schema first,
-- e.g. in Workbench set the default schema, or run:
--   CREATE DATABASE restocker
--       DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
--   USE restocker;
--
-- Load order: schema.sql -> seed/*.sql -> views.sql ->
--             procedures.sql -> triggers.sql -> events.sql
-- =====================================================

-- 1. CATEGORY
CREATE TABLE IF NOT EXISTS category (
    category_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE,
    is_perishable BOOLEAN NOT NULL DEFAULT TRUE,
    shelf_life_days INT NULL,
    CONSTRAINT chk_category_shelf_life
        CHECK (shelf_life_days IS NULL OR shelf_life_days > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- 2. SUPPLIER
CREATE TABLE IF NOT EXISTS supplier (
    supplier_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    lead_time_days INT NOT NULL DEFAULT 0,
    CONSTRAINT chk_supplier_lead_time
        CHECK (lead_time_days >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- 3. PRODUCT
-- unit_weight_kg is used by sp_match_donations to convert
-- units into NGO capacity (kg per day).
CREATE TABLE IF NOT EXISTS product (
    product_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    base_price DECIMAL(10,2) NOT NULL,
    unit_cost DECIMAL(10,2) NOT NULL,
    reorder_level INT NOT NULL DEFAULT 0,
    category_id INT NOT NULL,
    supplier_id INT NOT NULL,
    unit_weight_kg DECIMAL(8,3) NULL,

    CONSTRAINT chk_product_base_price
        CHECK (base_price >= 0),
    CONSTRAINT chk_product_unit_cost
        CHECK (unit_cost >= 0),
    CONSTRAINT chk_product_reorder_level
        CHECK (reorder_level >= 0),
    CONSTRAINT chk_product_unit_weight
        CHECK (unit_weight_kg IS NULL OR unit_weight_kg > 0),

    CONSTRAINT fk_product_category
        FOREIGN KEY (category_id)
        REFERENCES category(category_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,

    CONSTRAINT fk_product_supplier
        FOREIGN KEY (supplier_id)
        REFERENCES supplier(supplier_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,

    INDEX idx_product_category (category_id),
    INDEX idx_product_supplier (supplier_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- 4. INVENTORY_BATCH
-- original_price: price at receipt; markdowns are computed from it.
-- qty_reserved:   units held for approved donations; not sellable.
CREATE TABLE IF NOT EXISTS inventory_batch (
    batch_id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL,
    qty_received INT NOT NULL,
    qty_remaining INT NOT NULL,
    received_date DATE NOT NULL,
    expiry_date DATE NULL,
    current_price DECIMAL(10,2) NOT NULL,
    risk_score DECIMAL(5,4) NOT NULL DEFAULT 0.0000,
    status VARCHAR(30) NOT NULL DEFAULT 'ACTIVE',
    original_price DECIMAL(10,2) NOT NULL,
    qty_reserved INT NOT NULL DEFAULT 0,

    CONSTRAINT chk_batch_qty_received
        CHECK (qty_received > 0),
    CONSTRAINT chk_batch_qty_remaining
        CHECK (qty_remaining >= 0 AND qty_remaining <= qty_received),
    CONSTRAINT chk_batch_qty_reserved
        CHECK (qty_reserved >= 0 AND qty_reserved <= qty_remaining),
    CONSTRAINT chk_batch_dates
        CHECK (expiry_date IS NULL OR expiry_date >= received_date),
    CONSTRAINT chk_batch_current_price
        CHECK (current_price >= 0),
    CONSTRAINT chk_batch_original_price
        CHECK (original_price >= 0),
    CONSTRAINT chk_batch_risk_score
        CHECK (risk_score BETWEEN 0 AND 1),
    CONSTRAINT chk_batch_status
        CHECK (status IN ('ACTIVE', 'LOW_STOCK', 'EXPIRED',
                          'DEPLETED', 'DONATED')),

    CONSTRAINT fk_batch_product
        FOREIGN KEY (product_id)
        REFERENCES product(product_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,

    INDEX idx_batch_product (product_id),
    INDEX idx_batch_expiry (expiry_date),
    INDEX idx_batch_fefo (product_id, expiry_date, status),
    INDEX idx_batch_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- 5. PRICE_CHANGE
CREATE TABLE IF NOT EXISTS price_change (
    change_id INT AUTO_INCREMENT PRIMARY KEY,
    batch_id INT NOT NULL,
    old_price DECIMAL(10,2) NOT NULL,
    new_price DECIMAL(10,2) NOT NULL,
    discount_percent DECIMAL(5,2) NOT NULL,
    changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reason VARCHAR(255) NOT NULL,

    CONSTRAINT chk_price_change_old
        CHECK (old_price >= 0),
    CONSTRAINT chk_price_change_new
        CHECK (new_price >= 0),
    CONSTRAINT chk_price_change_discount
        CHECK (discount_percent BETWEEN 0 AND 100),

    CONSTRAINT fk_price_change_batch
        FOREIGN KEY (batch_id)
        REFERENCES inventory_batch(batch_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,

    INDEX idx_price_change_batch_date (batch_id, changed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- 6. NGO
CREATE TABLE IF NOT EXISTS ngo (
    ngo_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    capacity_kg_per_day DECIMAL(10,2) NOT NULL DEFAULT 0,
    lat DECIMAL(10,7) NULL,
    lng DECIMAL(10,7) NULL,
    accepts_categories JSON NULL,
    is_verified BOOLEAN NOT NULL DEFAULT FALSE,

    CONSTRAINT chk_ngo_capacity
        CHECK (capacity_kg_per_day >= 0),
    CONSTRAINT chk_ngo_lat
        CHECK (lat IS NULL OR lat BETWEEN -90 AND 90),
    CONSTRAINT chk_ngo_lng
        CHECK (lng IS NULL OR lng BETWEEN -180 AND 180)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- 7. DONATION
-- Lifecycle (see procedures.sql):
--   PENDING_APPROVAL -> (manager approves, stock reserved) -> OFFERED
--   OFFERED -> ACCEPTED (NGO) | REJECTED (NGO, reservation released)
--   ACCEPTED -> PICKED_UP (stock and reservation deducted)
--   PENDING_APPROVAL / OFFERED / ACCEPTED
--     -> CANCELLED (manager; reservation released)
--     -> EXPIRED   (pickup_by passed; reservation released)
-- offered_at is NULL until a manager approves the donation.
-- Phase 8: REJECTED / EXPIRED (never accepted) -> a manager may open the
--   next offer round (sp_escalate_donation_offer): a NEW row, 5% more off
--   the original price (50..70%), linked by previous_donation_id.
-- Phase 2A: cancelled_by / cancelled_at added and default status
-- changed to PENDING_APPROVAL (existing databases:
-- db/migrations/phase2a_001_donation_cancellation.sql).
CREATE TABLE IF NOT EXISTS donation (
    donation_id INT AUTO_INCREMENT PRIMARY KEY,
    batch_id INT NOT NULL,
    ngo_id INT NOT NULL,
    qty INT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING_APPROVAL',
    offered_at DATETIME NULL,
    pickup_by DATE NOT NULL,
    offer_unit_price DECIMAL(10,2) NULL,
    -- Phase 8 offer rounds (existing databases:
    -- db/migrations/phase8_001_donation_offer_rounds.sql, which also adds
    -- the offer-terms triggers). Not in the live `restocker` database.
    offer_original_price DECIMAL(10,2) NULL,
    offer_discount_percent TINYINT NULL,
    offer_round TINYINT NOT NULL DEFAULT 1,
    previous_donation_id INT NULL,
    approved_by VARCHAR(100) NULL,
    approved_at DATETIME NULL,
    responded_at DATETIME NULL,
    picked_up_at DATETIME NULL,
    picked_up_qty INT NOT NULL DEFAULT 0,
    rejection_reason VARCHAR(255) NULL,
    cancelled_by VARCHAR(100) NULL,
    cancelled_at DATETIME NULL,

    CONSTRAINT chk_donation_qty
        CHECK (qty > 0),
    CONSTRAINT chk_donation_picked_up_qty
        CHECK (picked_up_qty >= 0 AND picked_up_qty <= qty),
    CONSTRAINT chk_donation_status
        CHECK (status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED',
                          'REJECTED', 'PICKED_UP', 'CANCELLED',
                          'EXPIRED')),
    CONSTRAINT chk_donation_offer_discount
        CHECK (offer_discount_percent IS NULL OR offer_discount_percent IN (50, 55, 60, 65, 70)),
    CONSTRAINT chk_donation_offer_round
        CHECK (offer_round BETWEEN 1 AND 5),
    CONSTRAINT chk_donation_offer_terms
        CHECK (offer_discount_percent IS NULL
               OR (offer_original_price IS NOT NULL
                   AND offer_original_price >= 0
                   AND offer_unit_price = ROUND(offer_original_price * (100 - offer_discount_percent) / 100, 2)
                   AND offer_round * 5 + 45 = offer_discount_percent)),
    CONSTRAINT chk_donation_round_link
        CHECK ((offer_round = 1) = (previous_donation_id IS NULL)),

    CONSTRAINT fk_donation_previous
        FOREIGN KEY (previous_donation_id)
        REFERENCES donation(donation_id)
        ON UPDATE RESTRICT
        ON DELETE RESTRICT,

    CONSTRAINT fk_donation_batch
        FOREIGN KEY (batch_id)
        REFERENCES inventory_batch(batch_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,

    CONSTRAINT fk_donation_ngo
        FOREIGN KEY (ngo_id)
        REFERENCES ngo(ngo_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,

    UNIQUE KEY uq_donation_previous (previous_donation_id),
    INDEX idx_donation_batch (batch_id),
    INDEX idx_donation_ngo (ngo_id),
    INDEX idx_donation_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- 8. SALE (combined SALE + SALE_ITEM)
-- One row represents one product/batch line.
-- Multiple rows can share the same sale_id.
CREATE TABLE IF NOT EXISTS sale (
    sale_line_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    sale_id BIGINT NOT NULL,
    batch_id INT NOT NULL,
    sale_date DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    channel VARCHAR(30) NOT NULL,
    qty INT NOT NULL,
    unit_price DECIMAL(10,2) NOT NULL,
    discount DECIMAL(5,2) NOT NULL DEFAULT 0,

    CONSTRAINT chk_sale_qty
        CHECK (qty > 0),
    CONSTRAINT chk_sale_unit_price
        CHECK (unit_price >= 0),
    CONSTRAINT chk_sale_discount
        CHECK (discount BETWEEN 0 AND 100),
    CONSTRAINT chk_sale_channel
        CHECK (channel IN ('IN_STORE', 'ONLINE')),

    CONSTRAINT fk_sale_batch
        FOREIGN KEY (batch_id)
        REFERENCES inventory_batch(batch_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,

    INDEX idx_sale_id (sale_id),
    INDEX idx_sale_batch (batch_id),
    INDEX idx_sale_date (sale_date),
    INDEX idx_sale_transaction_date (sale_id, sale_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- -----------------------------------------------------
-- batch_review_flag (Phase 5.3): staff flags a batch for manager review.
-- Not in the live `restocker` database (see db/migrations/phase5_3_001_batch_review_flag.sql).
-- -----------------------------------------------------
CREATE TABLE IF NOT EXISTS batch_review_flag (
    flag_id INT AUTO_INCREMENT PRIMARY KEY,
    batch_id INT NOT NULL,
    reason VARCHAR(30) NOT NULL,
    note VARCHAR(255) NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'OPEN',
    flagged_by VARCHAR(100) NOT NULL,
    flagged_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_by VARCHAR(100) NULL,
    resolved_at DATETIME NULL,
    resolution_note VARCHAR(255) NULL,
    open_batch_id INT GENERATED ALWAYS AS (IF(status = 'OPEN', batch_id, NULL)) STORED,

    CONSTRAINT chk_flag_reason
        CHECK (reason IN ('NEAR_EXPIRY', 'SLOW_MOVING', 'HIGH_RISK', 'OVERSTOCK', 'OTHER')),
    CONSTRAINT chk_flag_status
        CHECK (status IN ('OPEN', 'RESOLVED')),
    CONSTRAINT chk_flag_resolution
        CHECK ((status = 'OPEN' AND resolved_by IS NULL AND resolved_at IS NULL)
            OR (status = 'RESOLVED' AND resolved_by IS NOT NULL AND resolved_at IS NOT NULL)),
    CONSTRAINT chk_flag_other_note
        CHECK (reason <> 'OTHER' OR (note IS NOT NULL AND CHAR_LENGTH(TRIM(note)) > 0)),

    CONSTRAINT fk_flag_batch
        FOREIGN KEY (batch_id)
        REFERENCES inventory_batch(batch_id)
        ON UPDATE RESTRICT
        ON DELETE RESTRICT,

    UNIQUE KEY uq_flag_open_batch (open_batch_id),
    INDEX idx_flag_batch (batch_id),
    INDEX idx_flag_status_date (status, flagged_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
