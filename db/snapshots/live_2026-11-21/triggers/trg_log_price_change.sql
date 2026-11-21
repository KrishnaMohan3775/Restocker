CREATE DEFINER=`root`@`localhost` TRIGGER `trg_log_price_change` AFTER UPDATE ON `inventory_batch` FOR EACH ROW BEGIN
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
END