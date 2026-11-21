
-- =====================================================
-- RESTOCKER: DAILY INVENTORY EXPIRY EVENT
-- Automatically updates inventory batch statuses daily.
-- Synchronized with the live `restocker` database on 2026-11-21.
-- Exact live definitions: db/snapshots/live_2026-11-21/events/
-- Portable: no USE statement and no DEFINER; run with the target
-- schema selected. Safe to re-run (DROP ... IF EXISTS).
-- Live STARTS is an absolute timestamp (see snapshot);
-- here it is relative to the day the file is run.
-- =====================================================

-- Enable MySQL Event Scheduler (server-wide; needs SYSTEM_VARIABLES_ADMIN)
SET GLOBAL event_scheduler = ON;

DELIMITER $$

DROP EVENT IF EXISTS ev_daily_expiry_check$$

CREATE EVENT `ev_daily_expiry_check`
ON SCHEDULE EVERY 1 DAY
STARTS (CURRENT_DATE + INTERVAL 1 DAY)
ON COMPLETION NOT PRESERVE
ENABLE
DO BEGIN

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
