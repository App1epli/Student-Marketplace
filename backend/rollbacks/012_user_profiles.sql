-- Prefer an application rollback retaining this additive schema and user data.
-- This manual schema rollback is allowed only before profile/password edits.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM student_profiles)
       OR EXISTS (SELECT 1 FROM student_credentials WHERE session_version <> 0) THEN
        RAISE EXCEPTION 'Preserve edited profiles and session revocation state; use a forward fix';
    END IF;
END $$;
DROP TABLE student_profiles;
ALTER TABLE student_credentials DROP COLUMN session_version;
DROP INDEX idx_profile_purchase_buyer_date;
DROP INDEX idx_profile_seller_status_date;
DELETE FROM schema_migrations WHERE version='012_user_profiles.sql';
