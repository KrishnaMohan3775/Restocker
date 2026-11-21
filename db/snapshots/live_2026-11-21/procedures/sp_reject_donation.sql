CREATE DEFINER=`root`@`localhost` PROCEDURE `sp_reject_donation`(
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
END