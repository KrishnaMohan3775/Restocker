CREATE DEFINER=`root`@`localhost` EVENT `ev_daily_expiry_check` ON SCHEDULE EVERY 1 DAY STARTS '2026-11-21 00:00:00' ON COMPLETION NOT PRESERVE ENABLE DO BEGIN

    -- 1. Mark expired batches
    UPDATE inventory_batch
    SET status = 'EXPIRED'
    WHERE expiry_date < CURDATE()
      AND qty_remaining > 0
      AND status IN ('ACTIVE', 'LOW_STOCK');

    -- 2. Mark depleted batches
    UPDATE inventory_batch
    SET status = 'DEPLETED'
    WHERE qty_remaining = 0
      AND status IN ('ACTIVE', 'LOW_STOCK');

END