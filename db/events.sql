
USE restocker;

-- =====================================================
-- RESTOCKER: DAILY INVENTORY EXPIRY EVENT
-- Automatically updates inventory batch statuses daily.
-- =====================================================

-- Enable MySQL Event Scheduler
SET GLOBAL event_scheduler = ON;

DELIMITER $$

DROP EVENT IF EXISTS ev_daily_expiry_check$$

CREATE EVENT ev_daily_expiry_check
ON SCHEDULE EVERY 1 DAY
STARTS (CURRENT_DATE + INTERVAL 1 DAY)
DO
BEGIN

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

END$$

DELIMITER ;
