-- =====================================================
-- PHASE 5.5 MIGRATION 001: cross-role workflow audit events
--
-- Adds:
--   * table workflow_event (append-only audit log of workflow transitions)
--   * trg_donation_event_insert / trg_donation_event_update: one event per
--     donation creation and per donation STATUS change, written by the same
--     statement (same transaction) as the change itself, so an event can never
--     exist for a transition that rolled back
--   * trg_workflow_event_no_update / _no_delete: the log is append-only
--
-- Applied together with (by demo/apply_phase5_5.py, in this order):
--   1. this file's table
--   2. v_donation_batch_eligibility  from db/views.sql
--   3. db/procedures.sql             (sp_match_donations_for, approval risk re-check)
--   4. this file's triggers
--
-- Actor: the API sets the session variables @restocker_actor_role,
-- @restocker_actor_user_id and @restocker_actor_email on the connection that
-- calls a procedure and clears them afterwards (backend/db_utils.py). With no
-- actor set (the daily ev_daily_expiry_check event, manual SQL) the event is
-- recorded with actor_role = 'SYSTEM'.
--
-- No foreign keys, on purpose: batch_review_flag exists only where the Phase 5.3
-- migration was applied, and an append-only history must never block or be
-- blocked by changes to operational rows. Ids are indexed instead.
--
-- Idempotent: CREATE TABLE IF NOT EXISTS, DROP TRIGGER IF EXISTS + CREATE.
-- Targets: restocker_demo and restocker_test_demo_* only (the apply script
-- verifies the target). NOT for the live `restocker` database or the
-- synthetic databases.
-- =====================================================

CREATE TABLE IF NOT EXISTS workflow_event (
    event_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    occurred_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    entity_type VARCHAR(20) NOT NULL,
    action VARCHAR(40) NOT NULL,
    from_status VARCHAR(30) NULL,
    to_status VARCHAR(30) NULL,
    batch_id INT NOT NULL,
    donation_id INT NULL,
    flag_id INT NULL,
    ngo_id INT NULL,
    actor_role VARCHAR(20) NOT NULL,
    actor_user_id VARCHAR(64) NULL,
    actor_email VARCHAR(255) NULL,
    detail VARCHAR(255) NULL,

    CONSTRAINT chk_wf_entity
        CHECK (entity_type IN ('FLAG', 'DONATION')),
    CONSTRAINT chk_wf_actor_role
        CHECK (actor_role IN ('MANAGER', 'STAFF', 'NGO', 'SYSTEM')),
    CONSTRAINT chk_wf_refs
        CHECK ((entity_type = 'DONATION' AND donation_id IS NOT NULL)
            OR (entity_type = 'FLAG' AND flag_id IS NOT NULL)),

    INDEX idx_wf_batch (batch_id, event_id),
    INDEX idx_wf_donation (donation_id, event_id),
    INDEX idx_wf_flag (flag_id, event_id),
    INDEX idx_wf_time (occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DELIMITER $$

DROP TRIGGER IF EXISTS trg_donation_event_insert$$

CREATE TRIGGER trg_donation_event_insert
AFTER INSERT ON donation
FOR EACH ROW
BEGIN
    INSERT INTO workflow_event (
        entity_type, action, from_status, to_status,
        batch_id, donation_id, ngo_id,
        actor_role, actor_user_id, actor_email, detail
    ) VALUES (
        'DONATION', 'DONATION_MATCHED', NULL, NEW.status,
        NEW.batch_id, NEW.donation_id, NEW.ngo_id,
        COALESCE(@restocker_actor_role, 'SYSTEM'), @restocker_actor_user_id, @restocker_actor_email, NULL
    );
END$$

DROP TRIGGER IF EXISTS trg_donation_event_update$$

CREATE TRIGGER trg_donation_event_update
AFTER UPDATE ON donation
FOR EACH ROW
BEGIN
    IF NOT (OLD.status <=> NEW.status) THEN
        INSERT INTO workflow_event (
            entity_type, action, from_status, to_status,
            batch_id, donation_id, ngo_id,
            actor_role, actor_user_id, actor_email, detail
        ) VALUES (
            'DONATION', CONCAT('DONATION_', NEW.status), OLD.status, NEW.status,
            NEW.batch_id, NEW.donation_id, NEW.ngo_id,
            COALESCE(@restocker_actor_role, 'SYSTEM'), @restocker_actor_user_id, @restocker_actor_email,
            CASE WHEN NEW.status = 'REJECTED' THEN LEFT(NEW.rejection_reason, 255) ELSE NULL END
        );
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_workflow_event_no_update$$

CREATE TRIGGER trg_workflow_event_no_update
BEFORE UPDATE ON workflow_event
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'workflow_event is append-only';
END$$

DROP TRIGGER IF EXISTS trg_workflow_event_no_delete$$

CREATE TRIGGER trg_workflow_event_no_delete
BEFORE DELETE ON workflow_event
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'workflow_event is append-only';
END$$

DELIMITER ;
