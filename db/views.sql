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
-- Expired batches with remaining stock. Wasted quantity
-- excludes reserved units; cost is estimated at unit_cost.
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
  AND b.qty_remaining > 0;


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

    (
        SELECT COALESCE(SUM(b.qty_remaining), 0)
        FROM inventory_batch b
        WHERE b.expiry_date < CURDATE()
          AND b.qty_remaining > 0
    ) AS total_expired_units,

    (
        SELECT COUNT(*)
        FROM inventory_batch b
        WHERE b.expiry_date < CURDATE()
          AND b.qty_remaining > 0
    ) AS expired_batches;
