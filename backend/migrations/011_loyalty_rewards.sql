-- Additive: preserve historical prices, payment status, commission and payouts.
ALTER TABLE purchases
    ADD COLUMN loyalty_mode TEXT NOT NULL DEFAULT 'none' CHECK (loyalty_mode IN ('none','demo','verified')),
    ADD COLUMN loyalty_state TEXT NOT NULL DEFAULT 'pending' CHECK (loyalty_state IN ('pending','completed','failed','cancelled','refunded')),
    ADD COLUMN reward_points_redeemed BIGINT NOT NULL DEFAULT 0 CHECK (reward_points_redeemed >= 0),
    ADD COLUMN reward_cashback BIGINT NOT NULL DEFAULT 0 CHECK (reward_cashback >= 0),
    ADD COLUMN reward_redemption_limit BIGINT NOT NULL DEFAULT 0 CHECK (reward_redemption_limit >= 0),
    ADD COLUMN reward_money_paid NUMERIC(10,2),
    ADD COLUMN reward_platform_subsidy NUMERIC(10,2) NOT NULL DEFAULT 0,
    ADD COLUMN reward_verified_at TIMESTAMPTZ,
    ADD COLUMN reward_verification_reference TEXT;
UPDATE purchases SET reward_money_paid = agreed_price;
ALTER TABLE purchases ALTER COLUMN reward_money_paid SET NOT NULL;
ALTER TABLE purchases ADD CONSTRAINT reward_amounts_consistent CHECK (
    reward_money_paid >= 0 AND reward_platform_subsidy = reward_points_redeemed
    AND reward_money_paid + reward_platform_subsidy = agreed_price
    AND reward_points_redeemed <= reward_redemption_limit
    AND (loyalty_mode <> 'none' OR (reward_points_redeemed = 0 AND reward_cashback = 0))
);
CREATE UNIQUE INDEX idx_reward_verification_reference ON purchases(reward_verification_reference)
    WHERE reward_verification_reference IS NOT NULL;
-- Keep legacy INSERT statements working without requiring loyalty fields.
CREATE FUNCTION initialize_purchase_reward_money() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    NEW.reward_money_paid := COALESCE(NEW.reward_money_paid, NEW.agreed_price);
    RETURN NEW;
END $$;
CREATE TRIGGER purchase_reward_money BEFORE INSERT ON purchases
    FOR EACH ROW EXECUTE FUNCTION initialize_purchase_reward_money();

CREATE TABLE loyalty_accounts (
    account_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    student_id INTEGER NOT NULL UNIQUE REFERENCES students(student_id) ON DELETE RESTRICT,
    balance BIGINT NOT NULL DEFAULT 0,
    total_earned BIGINT NOT NULL DEFAULT 0 CHECK (total_earned >= 0),
    total_redeemed BIGINT NOT NULL DEFAULT 0 CHECK (total_redeemed >= 0),
    total_refunded BIGINT NOT NULL DEFAULT 0 CHECK (total_refunded >= 0 AND total_refunded <= total_redeemed),
    total_reversed BIGINT NOT NULL DEFAULT 0 CHECK (total_reversed >= 0 AND total_reversed <= total_earned),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (balance = total_earned - total_redeemed + total_refunded - total_reversed)
);
INSERT INTO loyalty_accounts(student_id) SELECT student_id FROM students;
CREATE FUNCTION create_student_loyalty_account() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO loyalty_accounts(student_id) VALUES (NEW.student_id);
    RETURN NEW;
END $$;
CREATE TRIGGER student_loyalty_account AFTER INSERT ON students
    FOR EACH ROW EXECUTE FUNCTION create_student_loyalty_account();

CREATE TABLE loyalty_transactions (
    transaction_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id BIGINT NOT NULL REFERENCES loyalty_accounts(account_id) ON DELETE RESTRICT,
    purchase_id INTEGER NOT NULL REFERENCES purchases(purchase_id) ON DELETE RESTRICT,
    transaction_type TEXT NOT NULL CHECK (transaction_type IN ('EARN','REDEEM','REDEEM_REFUND','CASHBACK_REVERSAL')),
    points BIGINT NOT NULL,
    reason_code TEXT NOT NULL CHECK (reason_code IN ('purchase_completed','checkout_redemption','purchase_refunded')),
    idempotency_key TEXT NOT NULL UNIQUE,
    mode TEXT NOT NULL CHECK (mode IN ('demo','verified')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(purchase_id, transaction_type),
    CHECK ((transaction_type IN ('EARN','REDEEM_REFUND') AND points > 0)
        OR (transaction_type IN ('REDEEM','CASHBACK_REVERSAL') AND points < 0))
);
CREATE INDEX idx_loyalty_history ON loyalty_transactions(account_id, transaction_id DESC);

-- All balance/counter updates occur in the same transaction as the ledger insert.
CREATE FUNCTION apply_loyalty_transaction() RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE a loyalty_accounts; p purchases; prior_points BIGINT;
BEGIN
    SELECT * INTO p FROM purchases WHERE purchase_id = NEW.purchase_id FOR UPDATE;
    SELECT * INTO a FROM loyalty_accounts WHERE account_id = NEW.account_id FOR UPDATE;
    IF a.student_id <> p.buyer_id OR NEW.mode <> p.loyalty_mode OR p.loyalty_mode = 'none'
       OR EXISTS (SELECT 1 FROM products WHERE product_id = p.product_id AND seller_id = p.buyer_id) THEN
        RAISE EXCEPTION 'Ineligible reward owner or purchase' USING ERRCODE = '23514';
    END IF;
    IF NEW.transaction_type = 'REDEEM' THEN
        IF p.loyalty_state <> 'pending' OR -NEW.points <> p.reward_points_redeemed
           OR a.balance < -NEW.points OR NEW.reason_code <> 'checkout_redemption' THEN
            RAISE EXCEPTION 'Invalid redemption' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.transaction_type = 'EARN' THEN
        IF p.loyalty_state <> 'completed' OR NEW.points <> p.reward_cashback
           OR NEW.reason_code <> 'purchase_completed'
           OR (p.reward_points_redeemed > 0 AND NOT EXISTS (SELECT 1 FROM loyalty_transactions
               WHERE purchase_id=p.purchase_id AND transaction_type='REDEEM' AND points=-p.reward_points_redeemed))
           OR (p.loyalty_mode = 'demo' AND p.payment_status <> 'Demo paid')
           OR (p.loyalty_mode = 'verified' AND (p.reward_verified_at IS NULL
               OR NULLIF(trim(p.reward_verification_reference), '') IS NULL OR p.payment_method = 'Demo Card')) THEN
            RAISE EXCEPTION 'Unverified reward completion' USING ERRCODE = '23514';
        END IF;
    ELSE
        SELECT points INTO prior_points FROM loyalty_transactions WHERE purchase_id = NEW.purchase_id
            AND transaction_type = CASE WHEN NEW.transaction_type = 'REDEEM_REFUND' THEN 'REDEEM' ELSE 'EARN' END;
        IF prior_points IS NULL OR NEW.points <> -prior_points OR p.loyalty_state NOT IN ('cancelled','failed','refunded')
            OR NEW.reason_code <> 'purchase_refunded' THEN
            RAISE EXCEPTION 'Invalid reward reversal' USING ERRCODE = '23514';
        END IF;
    END IF;
    UPDATE loyalty_accounts SET balance = balance + NEW.points,
        total_earned = total_earned + CASE WHEN NEW.transaction_type = 'EARN' THEN NEW.points ELSE 0 END,
        total_redeemed = total_redeemed + CASE WHEN NEW.transaction_type = 'REDEEM' THEN -NEW.points ELSE 0 END,
        total_refunded = total_refunded + CASE WHEN NEW.transaction_type = 'REDEEM_REFUND' THEN NEW.points ELSE 0 END,
        total_reversed = total_reversed + CASE WHEN NEW.transaction_type = 'CASHBACK_REVERSAL' THEN -NEW.points ELSE 0 END,
        updated_at = CURRENT_TIMESTAMP WHERE account_id = NEW.account_id;
    RETURN NEW;
END $$;
CREATE TRIGGER loyalty_transaction_balance AFTER INSERT ON loyalty_transactions
    FOR EACH ROW EXECUTE FUNCTION apply_loyalty_transaction();

CREATE FUNCTION reject_loyalty_ledger_change() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Reward ledger is append only' USING ERRCODE = '23514';
END $$;
CREATE TRIGGER loyalty_ledger_immutable BEFORE UPDATE OR DELETE ON loyalty_transactions
    FOR EACH ROW EXECUTE FUNCTION reject_loyalty_ledger_change();

CREATE FUNCTION protect_loyalty_account() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF (TG_OP = 'INSERT' AND (NEW.balance <> 0 OR NEW.total_earned <> 0 OR NEW.total_redeemed <> 0
        OR NEW.total_refunded <> 0 OR NEW.total_reversed <> 0))
       OR (TG_OP = 'UPDATE' AND pg_trigger_depth() < 2) THEN
        RAISE EXCEPTION 'Reward accounts change only through the ledger' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER loyalty_account_integrity BEFORE INSERT OR UPDATE ON loyalty_accounts
    FOR EACH ROW EXECUTE FUNCTION protect_loyalty_account();

CREATE FUNCTION protect_loyalty_purchase() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF (OLD.loyalty_state IN ('failed','cancelled','refunded') AND NEW.loyalty_state <> OLD.loyalty_state)
       OR (OLD.loyalty_state = 'completed' AND NEW.loyalty_state = 'pending') THEN
        RAISE EXCEPTION 'Reward purchase cannot be reopened' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM loyalty_transactions WHERE purchase_id = OLD.purchase_id)
       AND ROW(NEW.buyer_id, NEW.product_id, NEW.agreed_price, NEW.loyalty_mode, NEW.reward_points_redeemed,
           NEW.reward_cashback, NEW.reward_redemption_limit, NEW.reward_money_paid, NEW.reward_platform_subsidy)
       IS DISTINCT FROM ROW(OLD.buyer_id, OLD.product_id, OLD.agreed_price, OLD.loyalty_mode, OLD.reward_points_redeemed,
           OLD.reward_cashback, OLD.reward_redemption_limit, OLD.reward_money_paid, OLD.reward_platform_subsidy) THEN
        RAISE EXCEPTION 'Recorded reward amounts are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER loyalty_purchase_integrity BEFORE UPDATE ON purchases
    FOR EACH ROW EXECUTE FUNCTION protect_loyalty_purchase();
