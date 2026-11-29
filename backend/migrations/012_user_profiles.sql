-- Optional presentation metadata extends existing students; no user is replaced.
CREATE TABLE student_profiles (
    student_id INTEGER PRIMARY KEY REFERENCES students(student_id) ON DELETE CASCADE,
    biography TEXT NOT NULL DEFAULT '' CHECK (length(biography) <= 500),
    avatar_id UUID UNIQUE,
    avatar_data BYTEA,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((avatar_id IS NULL) = (avatar_data IS NULL)),
    CHECK (avatar_data IS NULL OR octet_length(avatar_data) BETWEEN 1 AND 1048576)
);
-- Zero preserves old signed sessions. Password changes increment the version
-- and invalidate that student's other sessions without signing out the group.
ALTER TABLE student_credentials ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0
    CHECK (session_version >= 0);
CREATE INDEX idx_profile_purchase_buyer_date ON purchases(buyer_id, purchase_date DESC, purchase_id DESC);
CREATE INDEX idx_profile_seller_status_date ON products(seller_id, status, listed_at DESC);
