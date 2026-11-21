
USE restocker;

-- =====================================================
-- RESTOCKER INVENTORY BATCH SEED
-- WARNING: rebuild-only. On a populated database the
-- ON DUPLICATE KEY UPDATE below resets quantities, dates,
-- prices and status of the seeded batches (1011-1303).
-- original_price is set on insert only and is never
-- overwritten on re-run.
-- =====================================================

INSERT INTO inventory_batch (
    batch_id,
    product_id,
    qty_received,
    qty_remaining,
    received_date,
    expiry_date,
    current_price,
    risk_score,
    status,
    original_price
)
SELECT
    (1000 + p.product_id * 10 + b.batch_no) AS batch_id,
    p.product_id,

    CASE b.batch_no
        WHEN 1 THEN 20
        WHEN 2 THEN 35
        ELSE 50
    END AS qty_received,

    CASE b.batch_no
        WHEN 1 THEN 12
        WHEN 2 THEN 30
        ELSE 45
    END AS qty_remaining,

    DATE_SUB(CURDATE(), INTERVAL
        CASE b.batch_no
            WHEN 1 THEN 5
            WHEN 2 THEN 3
            ELSE 1
        END DAY
    ) AS received_date,

    CASE
        WHEN c.is_perishable = 0 THEN NULL
        WHEN b.batch_no = 1 THEN DATE_SUB(CURDATE(), INTERVAL 2 DAY)
        WHEN b.batch_no = 2 THEN DATE_ADD(CURDATE(), INTERVAL 2 DAY)
        ELSE DATE_ADD(CURDATE(), INTERVAL 8 DAY)
    END AS expiry_date,

    p.base_price AS current_price,

    CASE
        WHEN c.is_perishable = 0 THEN 0.05
        WHEN b.batch_no = 1 THEN 0.85
        WHEN b.batch_no = 2 THEN 0.65
        ELSE 0.20
    END AS risk_score,

    'ACTIVE' AS status,

    p.base_price AS original_price

FROM product p
JOIN category c ON p.category_id = c.category_id
CROSS JOIN (
    SELECT 1 AS batch_no
    UNION ALL SELECT 2
    UNION ALL SELECT 3
) b
WHERE TRUE

ON DUPLICATE KEY UPDATE
    qty_received = VALUES(qty_received),
    qty_remaining = VALUES(qty_remaining),
    received_date = VALUES(received_date),
    expiry_date = VALUES(expiry_date),
    current_price = VALUES(current_price),
    risk_score = VALUES(risk_score),
    status = VALUES(status);
