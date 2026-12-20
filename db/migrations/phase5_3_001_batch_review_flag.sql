-- =====================================================
-- PHASE 5.3 MIGRATION 001: staff-to-manager batch review flags
--
-- Adds the table batch_review_flag. Staff flag a sellable batch for
-- manager attention; a manager resolves the flag. At most one OPEN flag
-- per batch (unique index on the generated column open_batch_id).
-- No existing table, row, procedure, view, trigger or event changes.
--
-- Idempotent (CREATE TABLE IF NOT EXISTS). New databases get the table
-- from schema.sql directly.
--
-- Applied to demo databases with demo/apply_review_flags.py, which only
-- accepts restocker_demo* / restocker_test_demo* targets.
-- NOT APPLIED to the live `restocker` database. Apply only after
-- approval, with a backup, and with the target schema selected.
--
-- Foreign key note: MySQL forbids CASCADE / SET NULL actions on the base
-- column of a stored generated column, so batch_id uses RESTRICT for both.
-- =====================================================

CREATE TABLE IF NOT EXISTS batch_review_flag (
    flag_id INT AUTO_INCREMENT PRIMARY KEY,
    batch_id INT NOT NULL,
    reason VARCHAR(30) NOT NULL,
    note VARCHAR(255) NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'OPEN',
    flagged_by VARCHAR(100) NOT NULL,
    flagged_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_by VARCHAR(100) NULL,
    resolved_at DATETIME NULL,
    resolution_note VARCHAR(255) NULL,
    open_batch_id INT GENERATED ALWAYS AS (IF(status = 'OPEN', batch_id, NULL)) STORED,

    CONSTRAINT chk_flag_reason
        CHECK (reason IN ('NEAR_EXPIRY', 'SLOW_MOVING', 'HIGH_RISK', 'OVERSTOCK', 'OTHER')),
    CONSTRAINT chk_flag_status
        CHECK (status IN ('OPEN', 'RESOLVED')),
    CONSTRAINT chk_flag_resolution
        CHECK ((status = 'OPEN' AND resolved_by IS NULL AND resolved_at IS NULL)
            OR (status = 'RESOLVED' AND resolved_by IS NOT NULL AND resolved_at IS NOT NULL)),
    CONSTRAINT chk_flag_other_note
        CHECK (reason <> 'OTHER' OR (note IS NOT NULL AND CHAR_LENGTH(TRIM(note)) > 0)),

    CONSTRAINT fk_flag_batch
        FOREIGN KEY (batch_id)
        REFERENCES inventory_batch(batch_id)
        ON UPDATE RESTRICT
        ON DELETE RESTRICT,

    UNIQUE KEY uq_flag_open_batch (open_batch_id),
    INDEX idx_flag_batch (batch_id),
    INDEX idx_flag_status_date (status, flagged_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
