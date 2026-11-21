-- =====================================================
-- PHASE 2A MIGRATION 001: donation table changes
--
-- Brings an existing database built from the 2026-11-21 baseline
-- (db/snapshots/live_2026-11-21/) up to the Phase 2A schema.sql:
--   * cancelled_by / cancelled_at columns
--   * default status PENDING_APPROVAL (was OFFERED)
-- New databases get these from schema.sql directly.
--
-- Run ONCE. A second run fails harmlessly with error 1060
-- (duplicate column); MySQL 8.0 DDL is atomic, so nothing changes.
--
-- NOT APPLIED to the live `restocker` database. Apply only after
-- approval, with a backup, and with the target schema selected.
-- Then re-run db/procedures.sql, db/views.sql and db/events.sql.
-- =====================================================

ALTER TABLE donation
    ADD COLUMN cancelled_by VARCHAR(100) NULL AFTER rejection_reason,
    ADD COLUMN cancelled_at DATETIME NULL AFTER cancelled_by,
    ALTER COLUMN status SET DEFAULT 'PENDING_APPROVAL';
