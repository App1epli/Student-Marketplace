-- Safe rollback for 013_database_optimization.sql.
-- Drops only the additive indexes introduced in migration 013 and removes its
-- version record from schema_migrations. Preserves all tables and user data.

DROP INDEX IF EXISTS idx_products_available_price_id;
DROP INDEX IF EXISTS idx_products_status_category_price_id;
DROP INDEX IF EXISTS idx_products_seller_listed_desc;
DROP INDEX IF EXISTS idx_purchases_date_id_desc;
DROP INDEX IF EXISTS idx_purchases_demo_completed_buyer;
DROP INDEX IF EXISTS idx_listing_promotions_window;
DROP INDEX IF EXISTS idx_conversations_buyer_id_desc;
DROP INDEX IF EXISTS idx_conversations_seller_id_desc;
DROP INDEX IF EXISTS idx_messages_sender_id;
DROP INDEX IF EXISTS idx_moderation_reports_status_id_desc;
DROP INDEX IF EXISTS idx_moderation_logs_target;

DELETE FROM schema_migrations WHERE version = '013_database_optimization.sql';
