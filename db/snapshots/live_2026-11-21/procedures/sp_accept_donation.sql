CREATE DEFINER=`root`@`localhost` PROCEDURE `sp_accept_donation`(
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
END