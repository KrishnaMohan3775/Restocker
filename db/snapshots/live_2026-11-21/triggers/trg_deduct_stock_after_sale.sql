CREATE DEFINER=`root`@`localhost` TRIGGER `trg_deduct_stock_after_sale` AFTER INSERT ON `sale` FOR EACH ROW BEGIN
    UPDATE inventory_batch
    SET
        status = CASE
            WHEN qty_remaining = NEW.qty THEN 'DEPLETED'
            ELSE status
        END,
        qty_remaining = qty_remaining - NEW.qty
    WHERE batch_id = NEW.batch_id;
END