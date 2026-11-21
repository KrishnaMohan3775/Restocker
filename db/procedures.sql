
-- =========================================================
-- RESTOCKER STORED PROCEDURES (7)
-- Synchronized with the live `restocker` database on 2026-11-21.
-- Exact live definitions: db/snapshots/live_2026-11-21/procedures/
-- Portable: no USE statement and no DEFINER; run with the target
-- schema selected. Safe to re-run (DROP ... IF EXISTS).
-- =========================================================

DELIMITER $$


-- =========================================================
-- PROCEDURE 1: PLACE SALE USING FEFO
-- Allocates the requested quantity from the earliest-expiring
-- batches, using only unreserved stock (qty_remaining - qty_reserved).
-- Row locks + one transaction; one sale_id shared by all lines.
-- discount = markdown vs original_price. Stock deduction is done by
-- trg_deduct_stock_after_sale. Returns sale_id as CHAR (JS-safe).
-- =========================================================

DROP PROCEDURE IF EXISTS sp_place_sale$$

CREATE PROCEDURE `sp_place_sale`(
    IN p_product_id INT,
    IN p_quantity INT,
    IN p_channel VARCHAR(30)
)
BEGIN
    DECLARE v_done BOOLEAN DEFAULT FALSE;
    DECLARE v_batch_id INT;
    DECLARE v_available_qty INT;
    DECLARE v_line_qty INT;
    DECLARE v_remaining INT;
    DECLARE v_current_price DECIMAL(10,2);
    DECLARE v_original_price DECIMAL(10,2);
    DECLARE v_discount DECIMAL(5,2);
    DECLARE v_sale_id BIGINT;

    DECLARE batch_cursor CURSOR FOR
        SELECT
            batch_id,
            qty_remaining - qty_reserved AS available_qty,
            current_price,
            original_price
        FROM inventory_batch
        WHERE product_id = p_product_id
          AND qty_remaining - qty_reserved > 0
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

    IF p_product_id IS NULL OR p_product_id <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Invalid product ID';
    END IF;

    IF p_quantity IS NULL OR p_quantity <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Sale quantity must be greater than zero';
    END IF;

    IF p_channel IS NULL OR p_channel NOT IN ('IN_STORE', 'ONLINE') THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Invalid sales channel';
    END IF;

    START TRANSACTION;

    SET v_remaining = p_quantity;
    SET v_sale_id = UUID_SHORT();

    OPEN batch_cursor;

    allocation_loop: LOOP
        FETCH batch_cursor
        INTO v_batch_id, v_available_qty,
             v_current_price, v_original_price;

        IF v_done OR v_remaining = 0 THEN
            LEAVE allocation_loop;
        END IF;

        SET v_line_qty = LEAST(v_remaining, v_available_qty);

        SET v_discount = CASE
            WHEN v_original_price > 0
                 AND v_current_price < v_original_price
            THEN ROUND(
                (v_original_price - v_current_price)
                / v_original_price * 100,
                2
            )
            ELSE 0
        END;

        INSERT INTO sale (
            sale_id,
            batch_id,
            sale_date,
            channel,
            qty,
            unit_price,
            discount
        )
        VALUES (
            v_sale_id,
            v_batch_id,
            CURRENT_TIMESTAMP,
            p_channel,
            v_line_qty,
            v_current_price,
            v_discount
        );

        SET v_remaining = v_remaining - v_line_qty;
    END LOOP;

    CLOSE batch_cursor;

    IF v_remaining > 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Insufficient available stock to complete sale';
    END IF;

    COMMIT;

    SELECT
        CAST(v_sale_id AS CHAR) AS sale_id,
        p_quantity AS quantity_sold,
        'SALE COMPLETED' AS result;
END$$


-- =========================================================
-- PROCEDURE 2: APPLY DYNAMIC MARKDOWNS
-- Uses days to expiry and risk score. Prices are calculated from
-- the batch original_price so discounts never compound.
-- Skips batches with reserved stock or an open donation
-- (PENDING_APPROVAL / OFFERED / ACCEPTED). Caller must COMMIT.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_apply_markdowns$$

CREATE PROCEDURE `sp_apply_markdowns`()
BEGIN
    UPDATE inventory_batch b
    SET b.current_price =
        CASE
            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 1
                 AND b.risk_score >= 0.60
                THEN ROUND(b.original_price * 0.50, 2)

            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 2
                 AND b.risk_score >= 0.50
                THEN ROUND(b.original_price * 0.65, 2)

            WHEN DATEDIFF(b.expiry_date, CURDATE()) <= 3
                 AND b.risk_score >= 0.40
                THEN ROUND(b.original_price * 0.80, 2)

            ELSE b.current_price
        END
    WHERE b.expiry_date IS NOT NULL
      AND b.expiry_date >= CURDATE()
      AND b.qty_remaining > 0
      AND b.qty_reserved = 0
      AND b.status IN ('ACTIVE', 'LOW_STOCK')

      AND NOT EXISTS (
          SELECT 1
          FROM donation d
          WHERE d.batch_id = b.batch_id
            AND d.status IN (
                'PENDING_APPROVAL',
                'OFFERED',
                'ACCEPTED'
            )
      )

      AND (
          (DATEDIFF(b.expiry_date, CURDATE()) <= 1
           AND b.risk_score >= 0.60
           AND b.current_price > ROUND(b.original_price * 0.50, 2))

          OR

          (DATEDIFF(b.expiry_date, CURDATE()) <= 2
           AND b.risk_score >= 0.50
           AND b.current_price > ROUND(b.original_price * 0.65, 2))

          OR

          (DATEDIFF(b.expiry_date, CURDATE()) <= 3
           AND b.risk_score >= 0.40
           AND b.current_price > ROUND(b.original_price * 0.80, 2))
      );
END$$


-- =========================================================
-- PROCEDURE 3: MATCH DONATIONS WITH NGOs
-- Creates PENDING_APPROVAL donation records (no stock reserved yet)
-- for high-risk batches (risk >= 0.70, >= 2 days to expiry).
-- Chooses the highest-capacity verified NGO that accepts the
-- category and still has kg capacity for the pickup date.
-- Quantity is limited by unreserved stock and NGO kg capacity.
-- Caller must COMMIT.
-- KNOWN ISSUE (Phase 2): rows inserted in the same run are not
-- counted against NGO capacity, so a run can overbook an NGO.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_match_donations$$

CREATE PROCEDURE `sp_match_donations`()
BEGIN

    INSERT INTO donation (
        batch_id,
        ngo_id,
        qty,
        status,
        offered_at,
        pickup_by,
        offer_unit_price
    )
    SELECT
        b.batch_id,
        n.ngo_id,

        LEAST(
            b.qty_remaining - b.qty_reserved,
            FLOOR(
                (
                    n.capacity_kg_per_day -
                    COALESCE((
                        SELECT SUM(d2.qty * p2.unit_weight_kg)
                        FROM donation d2
                        JOIN inventory_batch b2
                            ON b2.batch_id = d2.batch_id
                        JOIN product p2
                            ON p2.product_id = b2.product_id
                        WHERE d2.ngo_id = n.ngo_id
                          AND d2.pickup_by = b.expiry_date
                          AND d2.status IN (
                              'PENDING_APPROVAL',
                              'OFFERED',
                              'ACCEPTED'
                          )
                    ), 0)
                ) / p.unit_weight_kg
            )
        ),

        'PENDING_APPROVAL',
        NULL,
        b.expiry_date,
        ROUND(b.original_price * 0.50, 2)

    FROM inventory_batch b

    JOIN product p
        ON p.product_id = b.product_id

    JOIN category c
        ON c.category_id = p.category_id

    JOIN ngo n
        ON n.is_verified = 1
       AND n.capacity_kg_per_day > 0
       AND (
            n.accepts_categories IS NULL
            OR JSON_CONTAINS(
                n.accepts_categories,
                JSON_QUOTE(c.name)
            )
       )

    WHERE b.expiry_date IS NOT NULL
      AND DATEDIFF(b.expiry_date, CURDATE()) >= 2
      AND b.risk_score >= 0.70
      AND b.qty_remaining > b.qty_reserved
      AND p.unit_weight_kg > 0
      AND b.status IN ('ACTIVE', 'LOW_STOCK')

      AND NOT EXISTS (
          SELECT 1
          FROM donation d
          WHERE d.batch_id = b.batch_id
            AND d.status IN (
                'PENDING_APPROVAL',
                'OFFERED',
                'ACCEPTED'
            )
      )

      AND n.ngo_id = (
          SELECT n2.ngo_id
          FROM ngo n2
          WHERE n2.is_verified = 1
            AND n2.capacity_kg_per_day > 0
            AND (
                n2.accepts_categories IS NULL
                OR JSON_CONTAINS(
                    n2.accepts_categories,
                    JSON_QUOTE(c.name)
                )
            )
            AND (
                n2.capacity_kg_per_day -
                COALESCE((
                    SELECT SUM(d3.qty * p3.unit_weight_kg)
                    FROM donation d3
                    JOIN inventory_batch b3
                        ON b3.batch_id = d3.batch_id
                    JOIN product p3
                        ON p3.product_id = b3.product_id
                    WHERE d3.ngo_id = n2.ngo_id
                      AND d3.pickup_by = b.expiry_date
                      AND d3.status IN (
                          'PENDING_APPROVAL',
                          'OFFERED',
                          'ACCEPTED'
                      )
                ), 0)
            ) >= p.unit_weight_kg
          ORDER BY n2.capacity_kg_per_day DESC, n2.ngo_id
          LIMIT 1
      );

END$$


-- =========================================================
-- PROCEDURE 4: MANAGER APPROVES DONATION
-- PENDING_APPROVAL -> OFFERED. Reserves stock (qty_reserved += qty)
-- after re-checking unreserved stock and batch eligibility.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_approve_donation$$

CREATE PROCEDURE `sp_approve_donation`(
    IN p_donation_id INT,
    IN p_approved_by VARCHAR(100)
)
BEGIN
    DECLARE v_batch_id INT;
    DECLARE v_qty INT;
    DECLARE v_status VARCHAR(30);
    DECLARE v_remaining INT;
    DECLARE v_reserved INT;
    DECLARE v_batch_status VARCHAR(30);
    DECLARE v_expiry DATE;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_approved_by IS NULL OR TRIM(p_approved_by) = '' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Manager ID is required';
    END IF;

    START TRANSACTION;

    SELECT batch_id, qty, status
    INTO v_batch_id, v_qty, v_status
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status <> 'PENDING_APPROVAL' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Donation is not pending approval';
    END IF;

    SELECT qty_remaining, qty_reserved, status, expiry_date
    INTO v_remaining, v_reserved, v_batch_status, v_expiry
    FROM inventory_batch
    WHERE batch_id = v_batch_id
    FOR UPDATE;

    IF v_remaining - v_reserved < v_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Insufficient unreserved inventory';
    END IF;

    IF v_batch_status NOT IN ('ACTIVE', 'LOW_STOCK')
       OR v_expiry IS NULL
       OR DATEDIFF(v_expiry, CURDATE()) < 2 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Batch no longer meets donation eligibility';
    END IF;

    UPDATE inventory_batch
    SET qty_reserved = qty_reserved + v_qty
    WHERE batch_id = v_batch_id;

    UPDATE donation
    SET status = 'OFFERED',
        approved_by = p_approved_by,
        approved_at = CURRENT_TIMESTAMP,
        offered_at = CURRENT_TIMESTAMP
    WHERE donation_id = p_donation_id;

    COMMIT;

    SELECT 'Donation approved and stock reserved' AS result;
END$$


-- =========================================================
-- PROCEDURE 5: NGO ACCEPTS DONATION
-- OFFERED -> ACCEPTED. Does not change inventory.
-- KNOWN ISSUE (Phase 2): unknown donation_id returns success.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_accept_donation$$

CREATE PROCEDURE `sp_accept_donation`(
    IN p_donation_id INT
)
BEGIN
    DECLARE v_status VARCHAR(30);

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    SELECT status
    INTO v_status
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status <> 'OFFERED' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Only offered donations can be accepted';
    END IF;

    UPDATE donation
    SET status = 'ACCEPTED',
        responded_at = CURRENT_TIMESTAMP
    WHERE donation_id = p_donation_id;

    COMMIT;

    SELECT 'Donation accepted by NGO' AS result;
END$$


-- =========================================================
-- PROCEDURE 6: NGO REJECTS DONATION
-- OFFERED -> REJECTED. Releases the stock reservation.
-- KNOWN ISSUE (Phase 2): unknown donation_id returns success.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_reject_donation$$

CREATE PROCEDURE `sp_reject_donation`(
    IN p_donation_id INT,
    IN p_reason VARCHAR(255)
)
BEGIN
    DECLARE v_batch_id INT;
    DECLARE v_qty INT;
    DECLARE v_status VARCHAR(30);
    DECLARE v_reserved INT;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    SELECT batch_id, qty, status
    INTO v_batch_id, v_qty, v_status
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status <> 'OFFERED' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Only offered donations can be rejected';
    END IF;

    SELECT qty_reserved
    INTO v_reserved
    FROM inventory_batch
    WHERE batch_id = v_batch_id
    FOR UPDATE;

    IF v_reserved < v_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Reservation quantity is inconsistent';
    END IF;

    UPDATE inventory_batch
    SET qty_reserved = qty_reserved - v_qty
    WHERE batch_id = v_batch_id;

    UPDATE donation
    SET status = 'REJECTED',
        responded_at = CURRENT_TIMESTAMP,
        rejection_reason = COALESCE(NULLIF(TRIM(p_reason), ''), 'Rejected by NGO')
    WHERE donation_id = p_donation_id;

    COMMIT;

    SELECT 'Donation rejected and stock reservation released' AS result;
END$$


-- =========================================================
-- PROCEDURE 7: COMPLETE DONATION PICKUP
-- ACCEPTED -> PICKED_UP. Deducts qty_remaining and qty_reserved
-- and records picked_up_qty / picked_up_at.
-- KNOWN ISSUE (Phase 2): status CASE is evaluated after qty_remaining
-- is updated, so DEPLETED is set incorrectly; unknown donation_id
-- and NULL qty return success.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_complete_donation_pickup$$

CREATE PROCEDURE `sp_complete_donation_pickup`(
    IN p_donation_id INT,
    IN p_picked_up_qty INT
)
BEGIN
    DECLARE v_batch_id INT;
    DECLARE v_donation_qty INT;
    DECLARE v_status VARCHAR(30);
    DECLARE v_reserved INT;
    DECLARE v_remaining INT;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_picked_up_qty <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Pickup quantity must be positive';
    END IF;

    START TRANSACTION;

    SELECT batch_id, qty, status
    INTO v_batch_id, v_donation_qty, v_status
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status <> 'ACCEPTED' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Only accepted donations can be picked up';
    END IF;

    IF p_picked_up_qty <> v_donation_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Pickup quantity must match donation quantity';
    END IF;

    SELECT qty_remaining, qty_reserved
    INTO v_remaining, v_reserved
    FROM inventory_batch
    WHERE batch_id = v_batch_id
    FOR UPDATE;

    IF v_reserved < p_picked_up_qty
       OR v_remaining < p_picked_up_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Insufficient reserved inventory for pickup';
    END IF;

    UPDATE inventory_batch
    SET qty_remaining = qty_remaining - p_picked_up_qty,
        qty_reserved = qty_reserved - p_picked_up_qty,
        status = CASE
            WHEN qty_remaining = p_picked_up_qty THEN 'DEPLETED'
            ELSE status
        END
    WHERE batch_id = v_batch_id;

    UPDATE donation
    SET status = 'PICKED_UP',
        picked_up_qty = p_picked_up_qty,
        picked_up_at = CURRENT_TIMESTAMP
    WHERE donation_id = p_donation_id;

    COMMIT;

    SELECT 'Donation pickup completed and inventory deducted' AS result;
END$$

DELIMITER ;
