CREATE DEFINER=`root`@`localhost` PROCEDURE `sp_place_sale`(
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
END