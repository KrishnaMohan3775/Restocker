CREATE DEFINER=`root`@`localhost` PROCEDURE `sp_complete_donation_pickup`(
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
END