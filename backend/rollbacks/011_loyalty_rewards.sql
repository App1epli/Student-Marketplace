-- Only run after backup and with the old application version ready to restore.
-- This safe rollback refuses to destroy any financial audit entries.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM loyalty_transactions) THEN
        RAISE EXCEPTION 'Export and preserve the reward ledger; use a forward fix when rewards exist';
    END IF;
END $$;
DROP TRIGGER student_loyalty_account ON students;
DROP TRIGGER purchase_reward_money ON purchases;
DROP TRIGGER loyalty_purchase_integrity ON purchases;
DROP TABLE loyalty_transactions;
DROP TABLE loyalty_accounts;
DROP FUNCTION create_student_loyalty_account();
DROP FUNCTION initialize_purchase_reward_money();
DROP FUNCTION apply_loyalty_transaction();
DROP FUNCTION reject_loyalty_ledger_change();
DROP FUNCTION protect_loyalty_account();
DROP FUNCTION protect_loyalty_purchase();
ALTER TABLE purchases DROP CONSTRAINT reward_amounts_consistent;
DROP INDEX idx_reward_verification_reference;
ALTER TABLE purchases
    DROP COLUMN loyalty_mode, DROP COLUMN loyalty_state,
    DROP COLUMN reward_points_redeemed, DROP COLUMN reward_cashback,
    DROP COLUMN reward_redemption_limit, DROP COLUMN reward_money_paid,
    DROP COLUMN reward_platform_subsidy, DROP COLUMN reward_verified_at,
    DROP COLUMN reward_verification_reference;
DELETE FROM schema_migrations WHERE version='011_loyalty_rewards.sql';
