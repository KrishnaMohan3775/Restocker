
-- =========================================================
-- RESTOCKER STORED PROCEDURES (10)
-- Phase 2A (not yet applied to live): procedure 3 rewritten so a run
-- cannot overbook an NGO; 4-7 validated (MYSQL_ERRNO 5400/5404/5409)
-- and pickup fixed; 8-9 are new. Procedures 1-2 are unchanged.
-- Phase 8: procedure 10 (sp_escalate_donation_offer) is new; it needs
-- db/migrations/phase8_001_donation_offer_rounds.sql (demo databases only).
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
-- Batches are matched one at a time (earliest expiry first). For
-- each, the highest-capacity verified NGO that accepts the category
-- and still has kg capacity on the pickup date is chosen. Used
-- capacity includes donations created earlier in the same run, so
-- an NGO is never booked beyond capacity_kg_per_day.
-- Quantity is limited by unreserved stock and remaining capacity.
-- Commits its own work. Returns donations_created.
--
-- Phase 5.5: the batch rules live in v_donation_batch_eligibility
-- (views.sql). sp_match_donations_for(p_batch_id) applies them to all
-- eligible batches (p_batch_id NULL) or to one batch; there is no
-- parameter that relaxes any rule. sp_match_donations() keeps its
-- original signature and calls sp_match_donations_for(NULL).
-- =========================================================

DROP PROCEDURE IF EXISTS sp_match_donations_for$$

CREATE PROCEDURE `sp_match_donations_for`(
    IN p_batch_id INT
)
BEGIN
    DECLARE v_done BOOLEAN DEFAULT FALSE;
    DECLARE v_batch_id INT;
    DECLARE v_available INT;
    DECLARE v_expiry DATE;
    DECLARE v_unit_weight DECIMAL(8,3);
    DECLARE v_category VARCHAR(100);
    DECLARE v_original_price DECIMAL(10,2);
    DECLARE v_ngo_id INT;
    DECLARE v_free_kg DECIMAL(14,3);
    DECLARE v_qty INT;
    DECLARE v_created INT DEFAULT 0;

    DECLARE batch_cursor CURSOR FOR
        SELECT e.batch_id,
               e.qty_unreserved,
               e.expiry_date,
               e.unit_weight_kg,
               e.category_name,
               e.original_price
        FROM v_donation_batch_eligibility e
        WHERE e.eligible = 1
          AND (p_batch_id IS NULL OR e.batch_id = p_batch_id)
        ORDER BY e.expiry_date, e.risk_score DESC, e.batch_id;

    DECLARE CONTINUE HANDLER FOR NOT FOUND
        SET v_done = TRUE;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    OPEN batch_cursor;

    match_loop: LOOP
        FETCH batch_cursor
        INTO v_batch_id, v_available, v_expiry,
             v_unit_weight, v_category, v_original_price;

        IF v_done THEN
            LEAVE match_loop;
        END IF;

        SET v_ngo_id = NULL;
        SET v_free_kg = NULL;

        SELECT x.ngo_id, x.free_kg
        INTO v_ngo_id, v_free_kg
        FROM (
            SELECT
                n.ngo_id,
                n.capacity_kg_per_day,
                n.capacity_kg_per_day - COALESCE((
                    SELECT SUM(d.qty * p.unit_weight_kg)
                    FROM donation d
                    JOIN inventory_batch b
                        ON b.batch_id = d.batch_id
                    JOIN product p
                        ON p.product_id = b.product_id
                    WHERE d.ngo_id = n.ngo_id
                      AND d.pickup_by = v_expiry
                      AND d.status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')
                ), 0) AS free_kg
            FROM ngo n
            WHERE n.is_verified = 1
              AND n.capacity_kg_per_day > 0
              AND (
                  n.accepts_categories IS NULL
                  OR JSON_CONTAINS(n.accepts_categories, JSON_QUOTE(v_category))
              )
        ) x
        WHERE x.free_kg >= v_unit_weight
        ORDER BY x.capacity_kg_per_day DESC, x.ngo_id
        LIMIT 1;

        IF v_ngo_id IS NULL THEN
            -- No NGO has room; the empty SELECT also set v_done.
            SET v_done = FALSE;
            ITERATE match_loop;
        END IF;

        SET v_qty = LEAST(v_available, FLOOR(v_free_kg / v_unit_weight));

        IF v_qty > 0 THEN
            INSERT INTO donation (
                batch_id, ngo_id, qty, status,
                offered_at, pickup_by, offer_unit_price
            )
            VALUES (
                v_batch_id, v_ngo_id, v_qty, 'PENDING_APPROVAL',
                NULL, v_expiry, ROUND(v_original_price * 0.50, 2)
            );

            SET v_created = v_created + 1;
        END IF;
    END LOOP;

    CLOSE batch_cursor;

    COMMIT;

    SELECT v_created AS donations_created;
END$$


DROP PROCEDURE IF EXISTS sp_match_donations$$

CREATE PROCEDURE `sp_match_donations`()
BEGIN
    -- Store-wide matching: the same procedure and rules, all batches.
    CALL sp_match_donations_for(NULL);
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
    DECLARE v_status VARCHAR(30) DEFAULT NULL;
    DECLARE v_remaining INT DEFAULT NULL;
    DECLARE v_reserved INT;
    DECLARE v_batch_status VARCHAR(30);
    DECLARE v_expiry DATE;
    DECLARE v_risk DECIMAL(5,4);

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_donation_id IS NULL OR p_donation_id <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Invalid donation ID';
    END IF;

    IF p_approved_by IS NULL OR TRIM(p_approved_by) = '' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Manager ID is required';
    END IF;

    START TRANSACTION;

    SELECT batch_id, qty, status
    INTO v_batch_id, v_qty, v_status
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Donation not found';
    END IF;

    IF v_status <> 'PENDING_APPROVAL' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Donation is not pending approval';
    END IF;

    SELECT qty_remaining, qty_reserved, status, expiry_date, risk_score
    INTO v_remaining, v_reserved, v_batch_status, v_expiry, v_risk
    FROM inventory_batch
    WHERE batch_id = v_batch_id
    FOR UPDATE;

    IF v_remaining IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Inventory batch not found';
    END IF;

    -- Phase 5.5: re-check the donation risk threshold under the row lock,
    -- immediately before reserving (never assume risk_score is unchanged).
    IF v_risk IS NULL OR v_risk < 0.70 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Batch risk score is below the donation threshold (0.70)';
    END IF;

    IF v_remaining - v_reserved < v_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Insufficient unreserved inventory';
    END IF;

    IF v_batch_status NOT IN ('ACTIVE', 'LOW_STOCK')
       OR v_expiry IS NULL
       OR DATEDIFF(v_expiry, CURDATE()) < 2 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Batch no longer meets donation eligibility';
    END IF;

    UPDATE inventory_batch
    SET qty_reserved = qty_reserved + v_qty
    WHERE batch_id = v_batch_id;

    UPDATE donation
    SET status = 'OFFERED',
        approved_by = TRIM(p_approved_by),
        approved_at = CURRENT_TIMESTAMP,
        offered_at = CURRENT_TIMESTAMP
    WHERE donation_id = p_donation_id;

    COMMIT;

    SELECT 'Donation approved and stock reserved' AS result;
END$$


-- =========================================================
-- PROCEDURE 5: NGO ACCEPTS DONATION
-- OFFERED -> ACCEPTED. Does not change inventory.
-- Rejected once the pickup deadline (pickup_by) has passed.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_accept_donation$$

CREATE PROCEDURE `sp_accept_donation`(
    IN p_donation_id INT
)
BEGIN
    DECLARE v_status VARCHAR(30) DEFAULT NULL;
    DECLARE v_pickup_by DATE;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_donation_id IS NULL OR p_donation_id <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Invalid donation ID';
    END IF;

    START TRANSACTION;

    SELECT status, pickup_by
    INTO v_status, v_pickup_by
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Donation not found';
    END IF;

    IF v_status <> 'OFFERED' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Only offered donations can be accepted';
    END IF;

    IF v_pickup_by < CURDATE() THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Donation pickup deadline has passed';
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
-- =========================================================

DROP PROCEDURE IF EXISTS sp_reject_donation$$

CREATE PROCEDURE `sp_reject_donation`(
    IN p_donation_id INT,
    IN p_reason VARCHAR(255)
)
BEGIN
    DECLARE v_batch_id INT;
    DECLARE v_qty INT;
    DECLARE v_status VARCHAR(30) DEFAULT NULL;
    DECLARE v_reserved INT DEFAULT NULL;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_donation_id IS NULL OR p_donation_id <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Invalid donation ID';
    END IF;

    START TRANSACTION;

    SELECT batch_id, qty, status
    INTO v_batch_id, v_qty, v_status
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Donation not found';
    END IF;

    IF v_status <> 'OFFERED' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Only offered donations can be rejected';
    END IF;

    SELECT qty_reserved
    INTO v_reserved
    FROM inventory_batch
    WHERE batch_id = v_batch_id
    FOR UPDATE;

    IF v_reserved IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Inventory batch not found';
    END IF;

    IF v_reserved < v_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Reservation quantity is inconsistent';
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
-- New quantities are computed from the values read under the row
-- lock, so the batch becomes DEPLETED only when the resulting
-- qty_remaining is zero; otherwise its status is left unchanged.
-- Rejected once the pickup deadline (pickup_by) has passed, or if
-- the batch is not ACTIVE/LOW_STOCK or is past its expiry date.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_complete_donation_pickup$$

CREATE PROCEDURE `sp_complete_donation_pickup`(
    IN p_donation_id INT,
    IN p_picked_up_qty INT
)
BEGIN
    DECLARE v_batch_id INT;
    DECLARE v_donation_qty INT;
    DECLARE v_status VARCHAR(30) DEFAULT NULL;
    DECLARE v_pickup_by DATE;
    DECLARE v_reserved INT;
    DECLARE v_remaining INT DEFAULT NULL;
    DECLARE v_new_remaining INT;
    DECLARE v_new_reserved INT;
    DECLARE v_batch_status VARCHAR(30);
    DECLARE v_expiry DATE;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_donation_id IS NULL OR p_donation_id <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Invalid donation ID';
    END IF;

    IF p_picked_up_qty IS NULL OR p_picked_up_qty <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Pickup quantity must be positive';
    END IF;

    START TRANSACTION;

    SELECT batch_id, qty, status, pickup_by
    INTO v_batch_id, v_donation_qty, v_status, v_pickup_by
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Donation not found';
    END IF;

    IF v_status <> 'ACCEPTED' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Only accepted donations can be picked up';
    END IF;

    IF v_pickup_by < CURDATE() THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Donation pickup deadline has passed';
    END IF;

    IF p_picked_up_qty <> v_donation_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Pickup quantity must match donation quantity';
    END IF;

    SELECT qty_remaining, qty_reserved, status, expiry_date
    INTO v_remaining, v_reserved, v_batch_status, v_expiry
    FROM inventory_batch
    WHERE batch_id = v_batch_id
    FOR UPDATE;

    IF v_remaining IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Inventory batch not found';
    END IF;

    IF v_batch_status NOT IN ('ACTIVE', 'LOW_STOCK')
       OR (v_expiry IS NOT NULL AND v_expiry < CURDATE()) THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Batch is expired or not eligible for pickup';
    END IF;

    IF v_reserved < p_picked_up_qty
       OR v_remaining < p_picked_up_qty THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Insufficient reserved inventory for pickup';
    END IF;

    SET v_new_remaining = v_remaining - p_picked_up_qty;
    SET v_new_reserved  = v_reserved - p_picked_up_qty;

    UPDATE inventory_batch
    SET status = CASE
            WHEN v_new_remaining = 0 THEN 'DEPLETED'
            ELSE status
        END,
        qty_remaining = v_new_remaining,
        qty_reserved = v_new_reserved
    WHERE batch_id = v_batch_id;

    UPDATE donation
    SET status = 'PICKED_UP',
        picked_up_qty = p_picked_up_qty,
        picked_up_at = CURRENT_TIMESTAMP
    WHERE donation_id = p_donation_id;

    COMMIT;

    SELECT 'Donation pickup completed and inventory deducted' AS result;
END$$


-- =========================================================
-- PROCEDURE 8: CANCEL DONATION (manager)
-- PENDING_APPROVAL / OFFERED / ACCEPTED -> CANCELLED, before pickup.
-- OFFERED and ACCEPTED hold a reservation, which is released.
-- Never changes qty_remaining. Records cancelled_by / cancelled_at.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_cancel_donation$$

CREATE PROCEDURE `sp_cancel_donation`(
    IN p_donation_id INT,
    IN p_cancelled_by VARCHAR(100)
)
BEGIN
    DECLARE v_batch_id INT;
    DECLARE v_qty INT;
    DECLARE v_status VARCHAR(30) DEFAULT NULL;
    DECLARE v_reserved INT DEFAULT NULL;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_donation_id IS NULL OR p_donation_id <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Invalid donation ID';
    END IF;

    IF p_cancelled_by IS NULL OR TRIM(p_cancelled_by) = '' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Cancelled-by user ID is required';
    END IF;

    START TRANSACTION;

    SELECT batch_id, qty, status
    INTO v_batch_id, v_qty, v_status
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Donation not found';
    END IF;

    IF v_status NOT IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED') THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409,
            MESSAGE_TEXT = 'Only pending, offered or accepted donations can be cancelled';
    END IF;

    IF v_status IN ('OFFERED', 'ACCEPTED') THEN
        SELECT qty_reserved
        INTO v_reserved
        FROM inventory_batch
        WHERE batch_id = v_batch_id
        FOR UPDATE;

        IF v_reserved IS NULL THEN
            SIGNAL SQLSTATE '45000'
            SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Inventory batch not found';
        END IF;

        IF v_reserved < v_qty THEN
            SIGNAL SQLSTATE '45000'
            SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Reservation quantity is inconsistent';
        END IF;

        UPDATE inventory_batch
        SET qty_reserved = qty_reserved - v_qty
        WHERE batch_id = v_batch_id;
    END IF;

    UPDATE donation
    SET status = 'CANCELLED',
        cancelled_by = TRIM(p_cancelled_by),
        cancelled_at = CURRENT_TIMESTAMP
    WHERE donation_id = p_donation_id;

    COMMIT;

    SELECT
        CASE WHEN v_status = 'PENDING_APPROVAL'
             THEN 'Donation cancelled'
             ELSE 'Donation cancelled and stock reservation released'
        END AS result;
END$$


-- =========================================================
-- PROCEDURE 9: EXPIRE OVERDUE DONATIONS
-- Open donations (PENDING_APPROVAL / OFFERED / ACCEPTED) whose
-- pickup_by date has passed become EXPIRED. Reservations held by
-- OFFERED / ACCEPTED donations are released in the same transaction.
-- Per batch: released = LEAST(expiring, GREATEST(qty_reserved - other, 0)),
-- where expiring / other = qty of overdue / still-valid OFFERED and
-- ACCEPTED donations, so units owned by valid donations are never
-- released. Batches where qty_reserved <> expiring + other are
-- counted in inconsistent_batches for manual review.
-- Idempotent; called daily by ev_daily_expiry_check.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_expire_donations$$

CREATE PROCEDURE `sp_expire_donations`()
BEGIN
    DECLARE v_candidates INT DEFAULT 0;
    DECLARE v_inconsistent INT DEFAULT 0;
    DECLARE v_units INT DEFAULT 0;
    DECLARE v_released INT DEFAULT 0;
    DECLARE v_expired INT DEFAULT 0;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    -- Lock the overdue open donations first (same lock order as the
    -- other donation procedures: donation, then inventory_batch).
    SELECT COUNT(*)
    INTO v_candidates
    FROM donation
    WHERE status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')
      AND pickup_by < CURDATE()
    FOR UPDATE;

    SELECT
        COALESCE(SUM(LEAST(x.expiring_qty, GREATEST(b.qty_reserved - x.other_qty, 0)) > 0), 0),
        COALESCE(SUM(LEAST(x.expiring_qty, GREATEST(b.qty_reserved - x.other_qty, 0))), 0),
        COALESCE(SUM(b.qty_reserved <> x.expiring_qty + x.other_qty), 0)
    INTO v_released, v_units, v_inconsistent
    FROM inventory_batch b
    JOIN
    (
        SELECT batch_id,
               SUM(CASE WHEN pickup_by < CURDATE() THEN qty ELSE 0 END) AS expiring_qty,
               SUM(CASE WHEN pickup_by >= CURDATE() THEN qty ELSE 0 END) AS other_qty
        FROM donation
        WHERE status IN ('OFFERED', 'ACCEPTED')
        GROUP BY batch_id
        HAVING expiring_qty > 0
    ) x
        ON x.batch_id = b.batch_id
    FOR UPDATE;

    UPDATE inventory_batch b
    JOIN
    (
        SELECT batch_id,
               SUM(CASE WHEN pickup_by < CURDATE() THEN qty ELSE 0 END) AS expiring_qty,
               SUM(CASE WHEN pickup_by >= CURDATE() THEN qty ELSE 0 END) AS other_qty
        FROM donation
        WHERE status IN ('OFFERED', 'ACCEPTED')
        GROUP BY batch_id
        HAVING expiring_qty > 0
    ) x
        ON x.batch_id = b.batch_id
    SET b.qty_reserved = b.qty_reserved - LEAST(x.expiring_qty, GREATEST(b.qty_reserved - x.other_qty, 0));

    UPDATE donation
    SET status = 'EXPIRED'
    WHERE status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')
      AND pickup_by < CURDATE();

    SET v_expired = ROW_COUNT();

    COMMIT;

    SELECT
        v_expired AS expired_donations,
        v_released AS batches_released,
        v_units AS units_released,
        v_inconsistent AS inconsistent_batches;
END$$


-- =========================================================
-- PROCEDURE 10: ESCALATE AN UNACCEPTED DONATION OFFER (manager)
-- Phase 8 (db/migrations/phase8_001_donation_offer_rounds.sql must be
-- applied first). Opens the next offer round for a batch whose current
-- round closed WITHOUT acceptance:
--   * the given donation is the batch's latest donation, was offered
--     (offered_at set) and is REJECTED or EXPIRED. OFFERED (still active),
--     PENDING_APPROVAL, ACCEPTED, PICKED_UP and CANCELLED are refused (5409);
--   * p_discount_percent is exactly the next level: current + 5, from
--     50 / 55 / 60 / 65 / 70 (70 is the hard maximum). Anything else is 5400;
--   * the batch still meets every donation rule of v_donation_batch_eligibility
--     (risk_score >= 0.70, >= 2 days to expiry, unreserved stock, unit weight,
--     ACTIVE/LOW_STOCK, no open donation), re-checked under row locks.
-- The new round is a NEW donation row linked by previous_donation_id (unique,
-- so a round can be replaced only once); the closed round is not modified.
-- Price = ROUND(original_price * (100 - discount) / 100, 2), from the batch
-- ORIGINAL price (never the markdown price). NGO and quantity use the same
-- rule as sp_match_donations_for (highest-capacity verified NGO that accepts
-- the category and has kg capacity on the pickup date). The manager's
-- confirmation is the approval: the row is created OFFERED and its quantity
-- reserved, exactly like sp_approve_donation; the closed round's reservation
-- was already released when it was rejected / expired, so stock is never
-- reserved twice. Lock order: donation, then inventory_batch.
-- Returns the new donation_id.
-- =========================================================

DROP PROCEDURE IF EXISTS sp_escalate_donation_offer$$

CREATE PROCEDURE `sp_escalate_donation_offer`(
    IN p_donation_id INT,
    IN p_discount_percent INT,
    IN p_escalated_by VARCHAR(100)
)
BEGIN
    DECLARE v_status VARCHAR(30) DEFAULT NULL;
    DECLARE v_batch_id INT;
    DECLARE v_offered_at DATETIME;
    DECLARE v_discount INT;
    DECLARE v_round INT;
    DECLARE v_newer INT DEFAULT 0;
    DECLARE v_open INT DEFAULT 0;
    DECLARE v_remaining INT DEFAULT NULL;
    DECLARE v_reserved INT;
    DECLARE v_batch_status VARCHAR(30);
    DECLARE v_expiry DATE;
    DECLARE v_risk DECIMAL(5,4);
    DECLARE v_original DECIMAL(10,2);
    DECLARE v_unit_weight DECIMAL(8,3);
    DECLARE v_category VARCHAR(100);
    DECLARE v_ngo_id INT;
    DECLARE v_free_kg DECIMAL(14,3);
    DECLARE v_qty INT;
    DECLARE v_price DECIMAL(10,2);
    DECLARE v_new_id INT;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_donation_id IS NULL OR p_donation_id <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Invalid donation ID';
    END IF;

    IF p_escalated_by IS NULL OR TRIM(p_escalated_by) = '' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Manager ID is required';
    END IF;

    IF p_discount_percent IS NULL OR p_discount_percent NOT IN (50, 55, 60, 65, 70) THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Discount must be 50, 55, 60, 65 or 70 percent';
    END IF;

    START TRANSACTION;

    SELECT batch_id, status, offered_at, offer_discount_percent, offer_round
    INTO v_batch_id, v_status, v_offered_at, v_discount, v_round
    FROM donation
    WHERE donation_id = p_donation_id
    FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Donation not found';
    END IF;

    IF v_status = 'OFFERED' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'The offer is still active; escalate only after it is rejected or expires';
    END IF;

    IF v_status IN ('ACCEPTED', 'PICKED_UP') THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'The offer was accepted; its discount and price are locked';
    END IF;

    IF v_status = 'CANCELLED' THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Cancelled donations cannot be escalated';
    END IF;

    IF v_status NOT IN ('REJECTED', 'EXPIRED') OR v_offered_at IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Only an offer that closed without acceptance can be escalated';
    END IF;

    IF v_discount IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'The offer terms of this donation were not recorded; it cannot be escalated';
    END IF;

    IF v_discount >= 70 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'The offer is already at the maximum discount (70%)';
    END IF;

    IF p_discount_percent <= v_discount THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'The new discount must be higher than the current discount';
    END IF;

    IF p_discount_percent <> v_discount + 5 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5400, MESSAGE_TEXT = 'Escalation goes one step at a time: only the next 5% level is allowed';
    END IF;

    -- The given round must be the batch's current one: no newer donation
    -- (an escalated round or a fresh match) exists. Locks those rows and the
    -- index gap, so a concurrent match / escalation for the batch waits.
    SELECT COUNT(*)
    INTO v_newer
    FROM donation
    WHERE batch_id = v_batch_id
      AND donation_id > p_donation_id
    FOR UPDATE;

    IF v_newer > 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'This offer has already been superseded by a newer offer for the batch';
    END IF;

    SELECT b.qty_remaining, b.qty_reserved, b.status, b.expiry_date, b.risk_score, b.original_price
    INTO v_remaining, v_reserved, v_batch_status, v_expiry, v_risk, v_original
    FROM inventory_batch b
    WHERE b.batch_id = v_batch_id
    FOR UPDATE;

    IF v_remaining IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5404, MESSAGE_TEXT = 'Inventory batch not found';
    END IF;

    SELECT p.unit_weight_kg, c.name
    INTO v_unit_weight, v_category
    FROM inventory_batch b
    JOIN product p ON p.product_id = b.product_id
    JOIN category c ON c.category_id = p.category_id
    WHERE b.batch_id = v_batch_id;

    SELECT COUNT(*)
    INTO v_open
    FROM donation
    WHERE batch_id = v_batch_id
      AND status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED');

    -- The donation eligibility rules (same as v_donation_batch_eligibility),
    -- on the locked row. A NULL never passes.
    IF v_risk IS NULL OR v_risk < 0.70 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Batch risk score is below the donation threshold (0.70)';
    END IF;

    IF v_expiry IS NULL OR DATEDIFF(v_expiry, CURDATE()) < 2
       OR v_batch_status NOT IN ('ACTIVE', 'LOW_STOCK') THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Batch no longer meets donation eligibility';
    END IF;

    IF v_remaining - v_reserved <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Insufficient unreserved inventory';
    END IF;

    IF v_unit_weight IS NULL OR v_unit_weight <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Product has no unit weight; NGO capacity cannot be checked';
    END IF;

    IF v_open > 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'The batch already has an open donation';
    END IF;

    -- NGO choice: the same rule as sp_match_donations_for.
    SET v_ngo_id = NULL;
    SET v_free_kg = NULL;

    SELECT x.ngo_id, x.free_kg
    INTO v_ngo_id, v_free_kg
    FROM (
        SELECT
            n.ngo_id,
            n.capacity_kg_per_day,
            n.capacity_kg_per_day - COALESCE((
                SELECT SUM(d.qty * p.unit_weight_kg)
                FROM donation d
                JOIN inventory_batch b
                    ON b.batch_id = d.batch_id
                JOIN product p
                    ON p.product_id = b.product_id
                WHERE d.ngo_id = n.ngo_id
                  AND d.pickup_by = v_expiry
                  AND d.status IN ('PENDING_APPROVAL', 'OFFERED', 'ACCEPTED')
            ), 0) AS free_kg
        FROM ngo n
        WHERE n.is_verified = 1
          AND n.capacity_kg_per_day > 0
          AND (
              n.accepts_categories IS NULL
              OR JSON_CONTAINS(n.accepts_categories, JSON_QUOTE(v_category))
          )
    ) x
    WHERE x.free_kg >= v_unit_weight
    ORDER BY x.capacity_kg_per_day DESC, x.ngo_id
    LIMIT 1;

    IF v_ngo_id IS NULL THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'No verified NGO that accepts this category has capacity on the pickup date';
    END IF;

    SET v_qty = LEAST(v_remaining - v_reserved, FLOOR(v_free_kg / v_unit_weight));

    IF v_qty <= 0 THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'No NGO capacity for this batch on the pickup date';
    END IF;

    SET v_price = ROUND(v_original * (100 - p_discount_percent) / 100, 2);

    INSERT INTO donation (
        batch_id, ngo_id, qty, status,
        offered_at, pickup_by, offer_unit_price,
        offer_original_price, offer_discount_percent, offer_round, previous_donation_id,
        approved_by, approved_at
    )
    VALUES (
        v_batch_id, v_ngo_id, v_qty, 'OFFERED',
        CURRENT_TIMESTAMP, v_expiry, v_price,
        v_original, p_discount_percent, v_round + 1, p_donation_id,
        TRIM(p_escalated_by), CURRENT_TIMESTAMP
    );

    SET v_new_id = LAST_INSERT_ID();

    UPDATE inventory_batch
    SET qty_reserved = qty_reserved + v_qty
    WHERE batch_id = v_batch_id;

    COMMIT;

    SELECT
        v_new_id AS donation_id,
        p_discount_percent AS offer_discount_percent,
        v_price AS offer_unit_price,
        'Offer escalated: new round offered and stock reserved' AS result;
END$$

DELIMITER ;
