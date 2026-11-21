
USE restocker;

DELIMITER $$

-- =========================================================
-- PROCEDURE 1: PLACE SALE USING FEFO
-- Allocates requested quantity from earliest-expiring batches.
-- Uses row locks and one transaction ID for all sale lines.
-- Stock deduction is handled by the existing sale trigger.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_place_sale$$

CREATE PROCEDURE sp_place_sale(
    IN p_product_id INT,
    IN p_quantity INT,
    IN p_channel VARCHAR(30)
)
BEGIN
    DECLARE v_done BOOLEAN DEFAULT FALSE;
    DECLARE v_batch_id INT;
    DECLARE v_batch_qty INT;
    DECLARE v_line_qty INT;
    DECLARE v_remaining INT;
    DECLARE v_sale_id BIGINT;

    DECLARE batch_cursor CURSOR FOR
        SELECT batch_id, qty_remaining
        FROM inventory_batch
        WHERE product_id = p_product_id
          AND qty_remaining > 0
          AND status IN ('ACTIVE', 'LOW_STOCK')
          AND (expiry_date IS NULL OR expiry_date >= CURDATE())
        ORDER BY
            CASE WHEN expiry_date IS NULL THEN 1 ELSE 0 END,
            expiry_date,
            received_date,
            batch_id
        FOR UPDATE;

    DECLARE CONTINUE HANDLER FOR NOT FOUND
        SET v_done = TRUE;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_quantity IS NULL OR p_quantity <= 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Sale quantity must be greater than zero';
    END IF;

    IF p_channel NOT IN ('IN_STORE', 'ONLINE') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Invalid sales channel';
    END IF;

    START TRANSACTION;

    SET v_remaining = p_quantity;
    SET v_sale_id = UUID_SHORT();

    OPEN batch_cursor;

    allocation_loop: LOOP
        FETCH batch_cursor INTO v_batch_id, v_batch_qty;

        IF v_done OR v_remaining = 0 THEN
            LEAVE allocation_loop;
        END IF;

        SET v_line_qty = LEAST(v_remaining, v_batch_qty);

        INSERT INTO sale (
            sale_id,
            batch_id,
            sale_date,
            channel,
            qty,
            unit_price,
            discount
        )
        SELECT
            v_sale_id,
            b.batch_id,
            CURRENT_TIMESTAMP,
            p_channel,
            v_line_qty,
            b.current_price,
            0
        FROM inventory_batch b
        WHERE b.batch_id = v_batch_id;

        SET v_remaining = v_remaining - v_line_qty;
    END LOOP;

    CLOSE batch_cursor;

    IF v_remaining > 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Insufficient available stock to complete sale';
    END IF;

    COMMIT;

    SELECT
        v_sale_id AS sale_id,
        p_quantity AS quantity_sold,
        'SALE COMPLETED' AS result;
END$$


-- =========================================================
-- PROCEDURE 2: APPLY DYNAMIC MARKDOWNS
-- Uses expiry days and risk score.
-- Prices are calculated from product base_price to avoid
-- repeatedly compounding discounts on every execution.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_apply_markdowns$$

CREATE PROCEDURE sp_apply_markdowns()
BEGIN
    UPDATE inventory_batch b
    JOIN product p
        ON p.product_id = b.product_id
    SET b.current_price =
        CASE
            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 1
                 AND b.risk_score >= 0.60
                THEN ROUND(p.base_price * 0.50, 2)

            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 2
                 AND b.risk_score >= 0.50
                THEN ROUND(p.base_price * 0.65, 2)

            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 3
                 AND b.risk_score >= 0.40
                THEN ROUND(p.base_price * 0.80, 2)

            ELSE b.current_price
        END
    WHERE b.expiry_date IS NOT NULL
      AND b.expiry_date >= CURDATE()
      AND b.qty_remaining > 0
      AND b.status IN ('ACTIVE', 'LOW_STOCK')
      AND (
          (DATEDIFF(b.expiry_date, CURDATE()) <= 1
           AND b.risk_score >= 0.60
           AND b.current_price > ROUND(p.base_price * 0.50, 2))
          OR
          (DATEDIFF(b.expiry_date, CURDATE()) <= 2
           AND b.risk_score >= 0.50
           AND b.current_price > ROUND(p.base_price * 0.65, 2))
          OR
          (DATEDIFF(b.expiry_date, CURDATE()) <= 3
           AND b.risk_score >= 0.40
           AND b.current_price > ROUND(p.base_price * 0.80, 2))
      );
END$$


-- =========================================================
-- PROCEDURE 3: MATCH DONATIONS WITH NGOs
-- Creates one offer per eligible batch.
-- Chooses the highest-capacity verified matching NGO.
-- NGO accepts category names stored as a JSON array.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_match_donations$$

CREATE PROCEDURE sp_match_donations()
BEGIN
    INSERT INTO donation (
        batch_id,
        ngo_id,
        qty,
        status,
        offered_at,
        pickup_by
    )
    SELECT
        b.batch_id,
        n.ngo_id,
        b.qty_remaining,
        'OFFERED',
        CURRENT_TIMESTAMP,
        b.expiry_date
    FROM inventory_batch b
    JOIN product p
        ON p.product_id = b.product_id
    JOIN category c
        ON c.category_id = p.category_id
    JOIN ngo n
        ON n.ngo_id = (
            SELECT n2.ngo_id
            FROM ngo n2
            WHERE n2.is_verified = TRUE
              AND n2.capacity_kg_per_day > 0
              AND (
                  n2.accepts_categories IS NULL
                  OR JSON_CONTAINS(
                      n2.accepts_categories,
                      JSON_QUOTE(c.name)
                  )
              )
            ORDER BY n2.capacity_kg_per_day DESC, n2.ngo_id
            LIMIT 1
        )
    WHERE b.expiry_date IS NOT NULL
      AND DATEDIFF(b.expiry_date, CURDATE()) BETWEEN 0 AND 1
      AND b.risk_score >= 0.60
      AND b.qty_remaining > 0
      AND b.status IN ('ACTIVE', 'LOW_STOCK')
      AND NOT EXISTS (
          SELECT 1
          FROM donation d
          WHERE d.batch_id = b.batch_id
            AND d.status IN ('OFFERED', 'ACCEPTED')
      );
END$$

DELIMITER ;
