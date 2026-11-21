CREATE DEFINER=`root`@`localhost` PROCEDURE `sp_approve_donation`(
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
END