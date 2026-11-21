CREATE DEFINER=`root`@`localhost` TRIGGER `trg_validate_sale_stock` BEFORE INSERT ON `sale` FOR EACH ROW BEGIN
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
END