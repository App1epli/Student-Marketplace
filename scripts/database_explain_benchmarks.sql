-- =============================================================================
-- Student Marketplace — EXPLAIN (ANALYZE, BUFFERS) Benchmark Queries
-- =============================================================================
-- Назначение:
--   Набор реальных (read-only SELECT) запросов из backend-модулей проекта
--   для замера фактических планов выполнения, Seq Scan / Index Scan,
--   стоимости сортировок и числа буферных чтений до и после оптимизации.
--
-- Использование (ТОЛЬКО на локальной или тестовой БД):
--   psql "$TEST_DATABASE_URL" -f scripts/database_explain_benchmarks.sql
--
-- Примечание:
--   Используются демонстрационные ID из базового seed-набора (student_id = 1,
--   product_id = 1, category_id = 1, conversation_id = 1, report_id = 1).
--   Для нагрузочного тестирования рекомендуется предварительно наполнить
--   локальную тестовую БД большим объёмом синтетических строк (1k–50k).
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Главная страница каталога (backend/app.py :: catalog)
--    Обратите внимание на 7 подзапросов и агрегированный LEFT JOIN и сортировку без LIMIT.
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT p.product_id, p.product_name, p.description, p.price,
    p.item_condition, p.status, c.category_name, s.full_name AS seller, s.student_id AS seller_id,
    (SELECT photo_id FROM product_photos ph WHERE ph.product_id=p.product_id ORDER BY position LIMIT 1) AS photo_id,
    EXISTS (SELECT 1 FROM liked_products WHERE product_id=p.product_id AND student_id=1) AS liked,
    (SELECT student_id FROM product_bookings WHERE product_id=p.product_id AND expires_at>CURRENT_TIMESTAMP) AS booked_by,
    (SELECT expires_at FROM product_bookings WHERE product_id=p.product_id AND expires_at>CURRENT_TIMESTAMP) AS booking_expires,
    (SELECT ROUND(AVG(stars),1) FROM product_ratings WHERE product_id=p.product_id) AS product_rating,
    (SELECT COUNT(*) FROM product_ratings WHERE product_id=p.product_id) AS product_rating_count,
    (SELECT stars FROM product_ratings WHERE product_id=p.product_id AND student_id=1) AS my_stars,
    sr.rating AS rating,
    COALESCE(sr.review_count, 0) AS review_count
FROM products p
JOIN categories c ON c.category_id=p.category_id
JOIN students s ON s.student_id=p.seller_id
LEFT JOIN (
    SELECT pr.seller_id,
           ROUND(AVG(rv.stars), 1) AS rating,
           COUNT(*) AS review_count
    FROM seller_reviews rv
    JOIN purchases pu ON pu.purchase_id=rv.purchase_id
    JOIN products pr ON pr.product_id=pu.product_id
    WHERE (pu.buyer_id <> pr.seller_id
        AND pu.loyalty_state NOT IN ('cancelled','failed','refunded')
        AND ((pu.loyalty_mode='none' AND pu.payment_status='Demo paid')
        OR (pu.loyalty_mode='demo' AND pu.loyalty_state='completed' AND pu.payment_status='Demo paid')
        OR (pu.loyalty_mode='verified' AND pu.loyalty_state='completed'
            AND pu.payment_method <> 'Demo Card'
            AND pu.reward_verified_at IS NOT NULL
            AND NULLIF(trim(pu.reward_verification_reference),'') IS NOT NULL)))
    GROUP BY pr.seller_id
) sr ON sr.seller_id=s.student_id
WHERE p.status = 'Available'
ORDER BY CASE p.status WHEN 'Available' THEN 0 ELSE 1 END, p.price, p.product_id;

-- -----------------------------------------------------------------------------
-- 2. Поиск по каталогу (backend/app.py :: catalog с ?q=Calculator)
--    Демонстрирует Seq Scan из-за LIKE '%...%' по 4 полям.
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT p.product_id, p.product_name, p.price, c.category_name, s.full_name AS seller
FROM products p
JOIN categories c ON c.category_id=p.category_id
JOIN students s ON s.student_id=p.seller_id
WHERE p.status = 'Available'
  AND (p.product_name LIKE '%Calculator%'
       OR p.description LIKE '%Calculator%'
       OR c.category_name LIKE '%Calculator%'
       OR s.full_name LIKE '%Calculator%')
ORDER BY CASE p.status WHEN 'Available' THEN 0 ELSE 1 END, p.price, p.product_id;

-- -----------------------------------------------------------------------------
-- 3. Блок горячих предложений в каталоге (backend/app.py :: hot_offers)
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT DISTINCT
    p.product_id,
    p.product_name,
    p.price,
    c.category_name,
    (SELECT photo_id FROM product_photos ph WHERE ph.product_id=p.product_id ORDER BY position LIMIT 1) AS photo_id
FROM products p
JOIN categories c ON c.category_id=p.category_id
JOIN listing_promotions lp ON lp.product_id = p.product_id
WHERE p.status = 'Available'
  AND lp.starts_at <= CURRENT_TIMESTAMP
  AND lp.expires_at > CURRENT_TIMESTAMP
ORDER BY p.product_id DESC
LIMIT 6;

-- -----------------------------------------------------------------------------
-- 4. История покупок (backend/app.py :: sales)
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT pu.purchase_id, pu.purchase_date, pu.agreed_price,
    pu.payment_method, pu.payment_status, pu.payment_reference, pu.buyer_id, pu.product_id, pu.loyalty_state,
    (SELECT stars FROM seller_reviews WHERE purchase_id=pu.purchase_id) AS review_stars,
    buyer.full_name AS buyer, p.product_name, seller.full_name AS seller
FROM purchases pu
JOIN students buyer ON buyer.student_id = pu.buyer_id
JOIN products p ON p.product_id = pu.product_id
JOIN students seller ON seller.student_id = p.seller_id
ORDER BY pu.purchase_date DESC, pu.purchase_id DESC;

-- -----------------------------------------------------------------------------
-- 5. Профиль: заказы покупателя и продажи продавца (backend/profiles.py :: order_rows)
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT pu.purchase_id, pu.product_id, pu.purchase_date, pu.agreed_price,
    pu.payment_status, pu.payment_method, pu.payment_reference,
    p.product_name, p.seller_id, buyer.full_name AS buyer, seller.full_name AS seller, c.category_name,
    (SELECT photo_id FROM product_photos WHERE product_id=p.product_id ORDER BY position LIMIT 1) AS photo_id,
    (SELECT stars FROM seller_reviews WHERE purchase_id=pu.purchase_id) AS review_stars,
    (SELECT comment FROM seller_reviews WHERE purchase_id=pu.purchase_id) AS review_comment,
    COALESCE((SELECT SUM(points) FROM loyalty_transactions WHERE purchase_id=pu.purchase_id AND transaction_type IN ('EARN','CASHBACK_REVERSAL')),0) AS cashback,
    (SELECT conversation_id FROM conversations WHERE product_id=p.product_id AND buyer_id=pu.buyer_id) AS conversation_id
FROM purchases pu
JOIN products p ON p.product_id=pu.product_id
JOIN categories c ON c.category_id=p.category_id
JOIN students buyer ON buyer.student_id=pu.buyer_id
JOIN students seller ON seller.student_id=p.seller_id
WHERE pu.buyer_id = 4
ORDER BY pu.purchase_date DESC, pu.purchase_id DESC
LIMIT 21 OFFSET 0;

EXPLAIN (ANALYZE, BUFFERS)
SELECT pu.purchase_id, pu.product_id, pu.purchase_date, pu.agreed_price,
    p.product_name, buyer.full_name AS buyer
FROM purchases pu
JOIN products p ON p.product_id=pu.product_id
JOIN students buyer ON buyer.student_id=pu.buyer_id
WHERE p.seller_id = 2
ORDER BY pu.purchase_date DESC, pu.purchase_id DESC
LIMIT 21 OFFSET 0;

-- -----------------------------------------------------------------------------
-- 6. Корзина (backend/cart.py :: get_cart_details)
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT p.product_id, p.product_name, p.description, p.price,
       p.item_condition, p.status, p.seller_id,
       s.full_name AS seller, c.category_name,
       (SELECT photo_id FROM product_photos
        WHERE product_id = p.product_id
        ORDER BY position ASC, photo_id ASC LIMIT 1) AS photo_id
FROM products p
JOIN students s ON s.student_id = p.seller_id
JOIN categories c ON c.category_id = p.category_id
WHERE p.product_id IN (1, 2, 3)
ORDER BY p.product_name ASC;

-- -----------------------------------------------------------------------------
-- 7. Мессенджер: список диалогов и лента сообщений
--    (backend/messenger.py :: get_user_conversations, updates)
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT c.conversation_id, p.product_name, p.product_id,
       buyer.student_id AS buyer_id, buyer.full_name AS buyer_name,
       seller.student_id AS seller_id, seller.full_name AS seller_name,
       (SELECT m.message_text FROM messages m WHERE m.conversation_id = c.conversation_id
        ORDER BY m.message_id DESC LIMIT 1) AS last_message,
       (SELECT to_char(m.sent_at, 'HH24:MI') FROM messages m WHERE m.conversation_id = c.conversation_id
        ORDER BY m.message_id DESC LIMIT 1) AS last_message_time,
       (SELECT m.sender_id FROM messages m WHERE m.conversation_id = c.conversation_id
        ORDER BY m.message_id DESC LIMIT 1) AS last_sender_id
FROM conversations c
JOIN products p ON p.product_id = c.product_id
JOIN students buyer ON buyer.student_id = c.buyer_id
JOIN students seller ON seller.student_id = c.seller_id
WHERE c.buyer_id = 1 OR c.seller_id = 1
ORDER BY c.conversation_id DESC;

EXPLAIN (ANALYZE, BUFFERS)
SELECT m.message_id, m.sender_id, m.message_text,
       to_char(m.sent_at, 'HH24:MI') AS sent_time,
       to_char(m.sent_at, 'YYYY-MM-DD HH24:MI:SS') AS sent_at,
       s.full_name AS sender
FROM messages m
JOIN students s ON s.student_id = m.sender_id
WHERE m.conversation_id = 1
ORDER BY m.message_id ASC
LIMIT 500;

-- -----------------------------------------------------------------------------
-- 8. Бонусная система (backend/loyalty.py :: history, dashboard orders)
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT t.*, p.loyalty_state, p.payment_reference, pr.product_name
FROM loyalty_transactions t
JOIN loyalty_accounts a ON a.account_id=t.account_id
JOIN purchases p ON p.purchase_id=t.purchase_id
JOIN products pr ON pr.product_id=p.product_id
WHERE a.student_id = 1
ORDER BY t.transaction_id DESC
LIMIT 21 OFFSET 0;

EXPLAIN (ANALYZE, BUFFERS)
SELECT pu.purchase_id, pu.payment_reference, pr.product_name
FROM purchases pu
JOIN products pr ON pr.product_id=pu.product_id
WHERE pu.buyer_id = 1
  AND pu.loyalty_mode = 'demo'
  AND pu.loyalty_state = 'completed'
ORDER BY pu.purchase_id DESC
LIMIT 20;

-- -----------------------------------------------------------------------------
-- 9. Администрирование и модерация (backend/admin.py :: reports, report_detail)
-- -----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT r.report_id, r.conversation_id, r.reason, r.explanation, r.status,
       to_char(r.created_at, 'YYYY-MM-DD HH24:MI') AS created_at,
       reporter.full_name AS reporter_name,
       p.product_name,
       buyer.full_name AS buyer_name,
       seller.full_name AS seller_name
FROM moderation_reports r
JOIN students reporter ON reporter.student_id = r.reporter_id
JOIN conversations c ON c.conversation_id = r.conversation_id
JOIN products p ON p.product_id = c.product_id
JOIN students buyer ON buyer.student_id = c.buyer_id
JOIN students seller ON seller.student_id = c.seller_id
WHERE r.status = 'Pending'
ORDER BY r.report_id DESC
LIMIT 100;

EXPLAIN (ANALYZE, BUFFERS)
SELECT l.log_id, l.action, l.details,
       to_char(l.created_at, 'YYYY-MM-DD HH24:MI:SS') AS created_at,
       s.full_name AS admin_name
FROM moderation_logs l
JOIN students s ON s.student_id = l.admin_id
WHERE l.target_type = 'report' AND l.target_id = 1
ORDER BY l.log_id DESC;
