-- =====================================================
-- RESTOCKER REPORTING VIEWS
--
-- Synchronized with the live `restocker` database on 2026-11-21.
-- Exact live definitions: db/snapshots/live_2026-11-21/views/
-- Portable: run with the target schema selected (no USE).
--
-- "Available" stock = qty_remaining - qty_reserved
-- (reserved units are held for approved donations).
-- =====================================================

-- 1. EXPIRING SOON
-- Shows batches expiring within the next 7 days.

CREATE OR REPLACE VIEW v_expiring_soon AS
SELECT
    b.batch_id,
    p.product_id,
    p.name AS product_name,
    c.name AS category_name,
    b.qty_remaining,
    b.expiry_date,
    DATEDIFF(b.expiry_date, CURDATE()) AS days_to_expiry,
    b.current_price,
    b.risk_score,
    b.status
FROM inventory_batch b
JOIN product p
    ON p.product_id = b.product_id
JOIN category c
    ON c.category_id = p.category_id
WHERE b.expiry_date BETWEEN CURDATE()
                        AND DATE_ADD(CURDATE(), INTERVAL 7 DAY)
  AND b.qty_remaining > 0
  AND b.status IN ('ACTIVE', 'LOW_STOCK');


-- =====================================================
-- 2. LOW STOCK
-- Aggregates available (unreserved, unexpired) stock across
-- ALL batches of each product.
-- =====================================================

CREATE OR REPLACE VIEW v_low_stock AS
SELECT
    p.product_id,
    p.name AS product_name,
    c.name AS category_name,
    p.reorder_level,
    COALESCE(SUM(
        CASE
            WHEN b.status IN ('ACTIVE', 'LOW_STOCK')
                 AND (b.expiry_date IS NULL
                      OR b.expiry_date >= CURDATE())
            THEN GREATEST(b.qty_remaining - b.qty_reserved, 0)
            ELSE 0
        END
    ), 0) AS total_available_stock
FROM product p
JOIN category c
    ON c.category_id = p.category_id
LEFT JOIN inventory_batch b
    ON b.product_id = p.product_id
GROUP BY
    p.product_id,
    p.name,
    c.name,
    p.reorder_level
HAVING total_available_stock <= p.reorder_level;


-- =====================================================
-- 3. WASTE
-- Expired batches with unreserved remaining stock (zero-waste
-- rows excluded). Cost is estimated at unit_cost.
-- v_impact reuses this view for its expired-stock figures.
-- =====================================================

CREATE OR REPLACE VIEW v_waste AS
SELECT
    b.batch_id,
    p.product_id,
    p.name AS product_name,
    c.name AS category_name,
    b.qty_received,
    GREATEST(b.qty_remaining - b.qty_reserved, 0)
        AS wasted_quantity,
    b.received_date,
    b.expiry_date,
    b.current_price,
    ROUND(GREATEST(b.qty_remaining - b.qty_reserved, 0)
          * p.unit_cost, 2)
        AS estimated_waste_cost
FROM inventory_batch b
JOIN product p
    ON p.product_id = b.product_id
JOIN category c
    ON c.category_id = p.category_id
WHERE b.expiry_date < CURDATE()
  AND b.qty_remaining - b.qty_reserved > 0;


-- =====================================================
-- 4. IMPACT
-- Summarizes completed donations (actual picked-up units)
-- and expired stock. Quantities are units, not kilograms.
-- =====================================================

CREATE OR REPLACE VIEW v_impact AS
SELECT
    (
        SELECT COALESCE(SUM(d.picked_up_qty), 0)
        FROM donation d
        WHERE d.status = 'PICKED_UP'
    ) AS total_units_donated,

    (
        SELECT COUNT(*)
        FROM donation d
        WHERE d.status = 'PICKED_UP'
    ) AS completed_donations,

    -- Same definition of expired / wasted stock as v_waste.
    (
        SELECT COALESCE(SUM(w.wasted_quantity), 0)
        FROM v_waste w
    ) AS total_expired_units,

    (
        SELECT COUNT(*)
        FROM v_waste w
    ) AS expired_batches;


-- =====================================================
-- VIEW: v_donation_batch_eligibility  (Phase 5.5)
-- The donation-eligibility rules, one column per rule. This is the
-- single definition used by sp_match_donations_for (and therefore
-- sp_match_donations) and by GET /api/batches/<id>/donation-eligibility.
-- eligible = 1 exactly when the batch meets every rule. Each rule is
-- COALESCEd so a NULL never counts as a pass.
-- The view reads base tables only; it is safe on any RESTOCKER schema.
-- =====================================================

CREATE OR REPLACE VIEW v_donation_batch_eligibility AS
SELECT
    e.*,
    (e.risk_ok AND e.expiry_ok AND e.stock_ok AND e.weight_ok
        AND e.status_ok AND e.no_open_donation) AS eligible
FROM (
    SELECT
        b.batch_id,
        b.product_id,
        p.name AS product_name,
        c.name AS category_name,
        b.status,
        b.expiry_date,
        DATEDIFF(b.expiry_date, CURDATE()) AS days_to_expiry,
        b.risk_score,
        b.qty_remaining,
        b.qty_reserved,
        b.qty_remaining - b.qty_reserved AS qty_unreserved,
        p.unit_weight_kg,
        b.original_price,
        COALESCE(b.risk_score >= 0.70, 0) AS risk_ok,
        COALESCE(b.expiry_date IS NOT NULL
                 AND DATEDIFF(b.expiry_date, CURDATE()) >= 2, 0) AS expiry_ok,
        COALESCE(b.qty_remaining > b.qty_reserved, 0) AS stock_ok,
        COALESCE(p.unit_weight_kg > 0, 0) AS weight_ok,
        COALESCE(b.status IN ('ACTIVE', 'LOW_STOCK'), 0) AS status_ok,
        NOT EXISTS (
            SELECT 1
            FROM donation d
            WHERE d.batch_id = b.batch_id
              AND d.status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')
        ) AS no_open_donation
    FROM inventory_batch b
    JOIN product p
        ON p.product_id = b.product_id
    JOIN category c
        ON c.category_id = p.category_id
) e;
