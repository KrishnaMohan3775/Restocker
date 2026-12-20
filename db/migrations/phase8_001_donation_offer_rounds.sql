-- =====================================================
-- PHASE 8 MIGRATION 001: donation offer rounds (manager discount escalation)
--
-- An NGO offer is priced as a discount from the batch ORIGINAL selling price.
-- Round 1 (sp_match_donations_for) is always 50% off. When a round closes
-- without acceptance (REJECTED by the NGO, or EXPIRED), a manager may open the
-- next round one step higher: 50 -> 55 -> 60 -> 65 -> 70 (hard maximum), with
-- sp_escalate_donation_offer (db/procedures.sql). Each round is its own
-- donation row, linked to the round it replaces, so earlier terms are never
-- overwritten.
--
-- Adds to donation (all nullable or defaulted; no existing value changes):
--   offer_original_price    batch original_price the round was priced from
--   offer_discount_percent  50 / 55 / 60 / 65 / 70
--   offer_round             1..5, tied to the discount (round = (discount - 50) / 5 + 1)
--   previous_donation_id    the round this one replaces (UNIQUE: a round can be
--                           replaced at most once, which also stops a double escalation)
-- Backfill: rows whose offer_unit_price is exactly 50% of the batch original_price
-- (every row sp_match_donations has created) get offer_original_price and
-- offer_discount_percent = 50. Any other row keeps NULL terms (shown as unrecorded;
-- it cannot be escalated).
--
-- Triggers:
--   trg_donation_offer_terms_insert  BEFORE INSERT: a new row without recorded terms
--                                    (sp_match_donations_for) gets them from the batch
--   trg_donation_offer_terms_locked  BEFORE UPDATE: offer terms and round links are
--                                    immutable once written (5409)
--   trg_donation_event_insert        (Phase 5.5 trigger, redefined) a round created by
--                                    escalation is logged as DONATION_ESCALATED with its terms
--
-- Requires the Phase 5.5 migration (workflow_event). Not idempotent by itself
-- (ALTER TABLE ADD COLUMN): apply with demo/apply_offer_escalation.py, which checks
-- the current state first and installs sp_escalate_donation_offer from
-- db/procedures.sql. Targets: restocker_demo and restocker_test_demo_* only.
-- NOT APPLIED to the live `restocker` database.
-- =====================================================

ALTER TABLE donation
    ADD COLUMN offer_original_price DECIMAL(10,2) NULL AFTER offer_unit_price,
    ADD COLUMN offer_discount_percent TINYINT NULL AFTER offer_original_price,
    ADD COLUMN offer_round TINYINT NOT NULL DEFAULT 1 AFTER offer_discount_percent,
    ADD COLUMN previous_donation_id INT NULL AFTER offer_round,
    ADD CONSTRAINT chk_donation_offer_discount
        CHECK (offer_discount_percent IS NULL OR offer_discount_percent IN (50, 55, 60, 65, 70)),
    ADD CONSTRAINT chk_donation_offer_round
        CHECK (offer_round BETWEEN 1 AND 5),
    ADD CONSTRAINT chk_donation_offer_terms
        CHECK (offer_discount_percent IS NULL
               OR (offer_original_price IS NOT NULL
                   AND offer_original_price >= 0
                   AND offer_unit_price = ROUND(offer_original_price * (100 - offer_discount_percent) / 100, 2)
                   AND offer_round * 5 + 45 = offer_discount_percent)),
    ADD CONSTRAINT chk_donation_round_link
        CHECK ((offer_round = 1) = (previous_donation_id IS NULL)),
    ADD UNIQUE KEY uq_donation_previous (previous_donation_id),
    ADD CONSTRAINT fk_donation_previous
        FOREIGN KEY (previous_donation_id)
        REFERENCES donation(donation_id)
        ON UPDATE RESTRICT
        ON DELETE RESTRICT;

UPDATE donation d
JOIN inventory_batch b ON b.batch_id = d.batch_id
SET d.offer_original_price = b.original_price,
    d.offer_discount_percent = 50
WHERE d.offer_discount_percent IS NULL
  AND d.offer_unit_price = ROUND(b.original_price * 0.50, 2);

DELIMITER $$

DROP TRIGGER IF EXISTS trg_donation_offer_terms_insert$$

CREATE TRIGGER trg_donation_offer_terms_insert
BEFORE INSERT ON donation
FOR EACH ROW
BEGIN
    DECLARE v_original DECIMAL(10,2);

    IF NEW.offer_discount_percent IS NULL AND NEW.offer_unit_price IS NOT NULL THEN
        SELECT original_price INTO v_original
        FROM inventory_batch
        WHERE batch_id = NEW.batch_id;

        IF NEW.offer_unit_price = ROUND(v_original * 0.50, 2) THEN
            SET NEW.offer_original_price = v_original,
                NEW.offer_discount_percent = 50;
        END IF;
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_donation_offer_terms_locked$$

CREATE TRIGGER trg_donation_offer_terms_locked
BEFORE UPDATE ON donation
FOR EACH ROW
BEGIN
    IF NOT (OLD.offer_unit_price <=> NEW.offer_unit_price)
       OR NOT (OLD.offer_original_price <=> NEW.offer_original_price)
       OR NOT (OLD.offer_discount_percent <=> NEW.offer_discount_percent)
       OR NOT (OLD.offer_round <=> NEW.offer_round)
       OR NOT (OLD.previous_donation_id <=> NEW.previous_donation_id) THEN
        SIGNAL SQLSTATE '45000'
        SET MYSQL_ERRNO = 5409, MESSAGE_TEXT = 'Offer terms are locked; escalate to a new offer round instead';
    END IF;
END$$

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
        'DONATION',
        IF(NEW.previous_donation_id IS NULL, 'DONATION_MATCHED', 'DONATION_ESCALATED'),
        NULL, NEW.status,
        NEW.batch_id, NEW.donation_id, NEW.ngo_id,
        COALESCE(@restocker_actor_role, 'SYSTEM'), @restocker_actor_user_id, @restocker_actor_email,
        IF(NEW.previous_donation_id IS NULL, NULL,
           CONCAT('Round ', NEW.offer_round, ': ', NEW.offer_discount_percent, '% off original price ',
                  NEW.offer_original_price, ' = ', NEW.offer_unit_price, ' per unit (replaces donation #',
                  NEW.previous_donation_id, ')'))
    );
END$$

DELIMITER ;
