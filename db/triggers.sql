
-- =========================================================
-- RESTOCKER TRIGGERS (3)
-- Synchronized with the live `restocker` database on 2026-11-21.
-- Exact live definitions: db/snapshots/live_2026-11-21/triggers/
-- Portable: no USE statement and no DEFINER; run with the target
-- schema selected. Safe to re-run (DROP ... IF EXISTS).
-- =========================================================

DELIMITER $$


-- =========================================================
-- TRIGGER 1: VALIDATE SALE STOCK
-- Prevents selling more than the batch's unreserved stock and
-- selling from expired / depleted / donated batches.
-- =========================================================

DROP TRIGGER IF EXISTS trg_validate_sale_stock$$

CREATE TRIGGER `trg_validate_sale_stock` BEFORE INSERT ON `sale` FOR EACH ROW BEGIN
    DECLARE v_qty_remaining INT;
    DECLARE v_qty_reserved INT;
    DECLARE v_expiry_date DATE;
    DECLARE v_status VARCHAR(30);

    IF NEW.qty IS NULL OR NEW.qty <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Sale quantity must be greater than zero';
    END IF;

    SELECT qty_remaining, qty_reserved, expiry_date, status
    INTO v_qty_remaining, v_qty_reserved, v_expiry_date, v_status
    FROM inventory_batch
    WHERE batch_id = NEW.batch_id
    FOR UPDATE;

    IF v_qty_remaining - v_qty_reserved < NEW.qty THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Insufficient unreserved stock in inventory batch';
    END IF;

    IF v_status IN ('EXPIRED', 'DEPLETED', 'DONATED') THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'This inventory batch is not available for sale';
    END IF;

    IF v_expiry_date IS NOT NULL AND v_expiry_date < CURDATE() THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Cannot sell an expired batch';
    END IF;
END$$


-- =========================================================
-- TRIGGER 2: DEDUCT STOCK AFTER SALE
-- Updates remaining quantity after a sale line is added.
-- status is assigned BEFORE qty_remaining (MySQL evaluates SET
-- left to right), so it compares the pre-update quantity and marks
-- the batch DEPLETED exactly when it reaches zero.
-- =========================================================

DROP TRIGGER IF EXISTS trg_deduct_stock_after_sale$$

CREATE TRIGGER `trg_deduct_stock_after_sale` AFTER INSERT ON `sale` FOR EACH ROW BEGIN
    UPDATE inventory_batch
    SET
        status = CASE
            WHEN qty_remaining = NEW.qty THEN 'DEPLETED'
            ELSE status
        END,
        qty_remaining = qty_remaining - NEW.qty
    WHERE batch_id = NEW.batch_id;
END$$


-- =========================================================
-- TRIGGER 3: LOG PRICE CHANGES
-- Automatically records price history.
-- =========================================================

DROP TRIGGER IF EXISTS trg_log_price_change$$

CREATE TRIGGER `trg_log_price_change` AFTER UPDATE ON `inventory_batch` FOR EACH ROW BEGIN
    IF OLD.current_price <> NEW.current_price THEN

        INSERT INTO price_change (
            batch_id,
            old_price,
            new_price,
            discount_percent,
            changed_at,
            reason
        )
        VALUES (
            NEW.batch_id,
            OLD.current_price,
            NEW.current_price,
            CASE
                WHEN OLD.current_price = 0 THEN 0
                ELSE ROUND(
                    ((OLD.current_price - NEW.current_price)
                    / OLD.current_price) * 100,
                    2
                )
            END,
            CURRENT_TIMESTAMP,
            'Automatic price update'
        );

    END IF;
END$$

DELIMITER ;
