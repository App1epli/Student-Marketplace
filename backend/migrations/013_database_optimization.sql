-- 013_database_optimization.sql
-- Non-destructive performance indexes matched to real backend queries.
-- Additive only: preserves all existing tables, constraints, triggers, data, and indexes.
-- Compatible with transactional execution in backend/database.py (migrate_database).

-- 1. Main catalog listing: WHERE status = 'Available' ORDER BY price, product_id
CREATE INDEX IF NOT EXISTS idx_products_available_price_id
    ON products(price, product_id)
    WHERE status = 'Available';

-- 2. Category-filtered catalog listing: WHERE status = ? AND category_id = ? ORDER BY price, product_id
CREATE INDEX IF NOT EXISTS idx_products_status_category_price_id
    ON products(status, category_id, price, product_id);

-- 3. Seller profile listings tab (all statuses): WHERE seller_id = ? ORDER BY listed_at DESC, product_id DESC
CREATE INDEX IF NOT EXISTS idx_products_seller_listed_desc
    ON products(seller_id, listed_at DESC, product_id DESC);

-- 4. Sales history page: ORDER BY purchase_date DESC, purchase_id DESC
CREATE INDEX IF NOT EXISTS idx_purchases_date_id_desc
    ON purchases(purchase_date DESC, purchase_id DESC);

-- 5. Loyalty dashboard completed demo orders: WHERE buyer_id = ? AND loyalty_mode = 'demo' AND loyalty_state = 'completed' ORDER BY purchase_id DESC
CREATE INDEX IF NOT EXISTS idx_purchases_demo_completed_buyer
    ON purchases(buyer_id, purchase_id DESC)
    WHERE loyalty_mode = 'demo' AND loyalty_state = 'completed';

-- 6. Catalog hot offers: WHERE starts_at <= CURRENT_TIMESTAMP AND expires_at > CURRENT_TIMESTAMP
CREATE INDEX IF NOT EXISTS idx_listing_promotions_window
    ON listing_promotions(expires_at DESC, starts_at, product_id);

-- 7. Messenger & legacy inbox conversation lists: WHERE buyer_id = ? OR seller_id = ? ORDER BY conversation_id DESC
CREATE INDEX IF NOT EXISTS idx_conversations_buyer_id_desc
    ON conversations(buyer_id, conversation_id DESC);

CREATE INDEX IF NOT EXISTS idx_conversations_seller_id_desc
    ON conversations(seller_id, conversation_id DESC);

-- 8. Unindexed foreign key messages.sender_id -> students(student_id)
CREATE INDEX IF NOT EXISTS idx_messages_sender_id
    ON messages(sender_id);

-- 9. Admin moderation reports list filtered by status: WHERE status = ? ORDER BY report_id DESC
CREATE INDEX IF NOT EXISTS idx_moderation_reports_status_id_desc
    ON moderation_reports(status, report_id DESC);

-- 10. Admin report detail audit history: WHERE target_type = 'report' AND target_id = ? ORDER BY log_id DESC
CREATE INDEX IF NOT EXISTS idx_moderation_logs_target
    ON moderation_logs(target_type, target_id, log_id DESC);
