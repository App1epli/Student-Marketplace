-- Rollback for 014_orders_offers_coupons_requests.sql
DROP INDEX IF EXISTS idx_product_ratings_product;
DROP INDEX IF EXISTS idx_liked_products_student;
DROP INDEX IF EXISTS idx_product_bookings_active;
DROP INDEX IF EXISTS idx_price_offers_pending_product;
DROP INDEX IF EXISTS idx_seller_reviews_purchase_id;
DROP INDEX IF EXISTS idx_purchases_buyer_id;

DROP TABLE IF EXISTS request_responses;
DROP TABLE IF EXISTS item_requests;
DROP TABLE IF EXISTS price_offers;
DROP TABLE IF EXISTS order_items;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS coupons;
