# Связи между таблицами и ERD-диаграмма

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ описывает структуру всех основных таблиц базы данных Student Marketplace, их первичные ключи (`PRIMARY KEY`), внешние ключи (`FOREIGN KEY`), каскадные правила и визуальную ERD-диаграмму (Entity-Relationship Diagram — диаграмма «сущность-связь»).

## 2. Какую проблему решает

Без чёткой схемы связей и ограничений целостности на уровне СУБД в маркетплейсе возможны аномалии данных:

- продажа одного и того же товара дважды;
- удаление категории или студента с потерей истории сделок;
- несоответствие цены товара, комиссии платформы и выплаты продавцу;
- «осиротевшие» записи в корзине, избранном или акциях продвижения.

## 3. Как работала система до изменений

Изначально в `POSTGRES_SCHEMA` (`backend/database.py`) было 4 таблицы: `students`, `categories`, `products`, `purchases`. По мере развития проекта (PR #4–#17) схема была расширена до полной реляционной модели с поддержкой аутентификации, отзывов, рейтингов, корзины, комиссий, продвижения, заказов и уведомлений.

## 4. Что было добавлено или улучшено

Вклад **Daulet Tanirberdi** в структуру таблиц и связей:

- **Миграция `007_seller_commission.sql`:** добавлены столбцы `platform_fee`, `seller_payout`, `commission_rate` в `purchases` с `CHECK`-ограничением `seller_payout + platform_fee = agreed_price`.
- **Миграция `008_hot_offers.sql`:** создана таблица `listing_promotions` со связями на `products(product_id)` и `students(student_id)` и проверкой `duration_days IN (1, 3, 7)` и `expires_at > starts_at`.
- **Миграция `009_shopping_cart.sql`:** создана таблица `cart_items` с составной уникальностью `(student_id, product_id)` и каскадным удалением `ON DELETE CASCADE`.
- **Миграция `013_database_optimization.sql`:** добавлены 10 индексов без изменения существующих связей и ограничений.

Функционал других участников команды (описан для полноты общей ERD): `student_credentials`, `demo_cards`, `product_photos`, `product_ratings`, `seller_reviews`, `liked_products`, `product_bookings`, `conversations`, `messages`, `moderation_reports`, `loyalty_*`, `coupons`, `orders`, `order_items`, `price_offers`, `item_requests`, `request_responses`, `notifications`.

## 5. Какие файлы отвечают за реализацию

| Файл | Роль |
|---|---|
| `backend/database.py` | Базовые таблицы `students`, `categories`, `products`, `purchases` |
| `backend/migrations/007_seller_commission.sql` | Поля комиссии и инвариант суммы в `purchases` |
| `backend/migrations/008_hot_offers.sql` | Таблица `listing_promotions` |
| `backend/migrations/009_shopping_cart.sql` | Таблица `cart_items` |
| `backend/migrations/001`–`015` | Полная эволюция схемы БД |

## 6. Подробное объяснение принципа работы (ERD-диаграмма)

```mermaid
erDiagram
    students ||--o{ products : "sells (seller_id)"
    categories ||--o{ products : "categorizes (category_id)"
    students ||--o{ purchases : "buys (buyer_id)"
    products ||--o| purchases : "sold_in (product_id UNIQUE)"
    purchases ||--o| seller_reviews : "reviewed_in"
    products ||--o{ product_photos : "has"
    products ||--o{ product_ratings : "rated_by"
    students ||--o{ product_ratings : "rates"
    products ||--o{ listing_promotions : "promoted_in"
    students ||--o{ listing_promotions : "promotes"
    students ||--o{ cart_items : "has_in_cart"
    products ||--o{ cart_items : "added_to"
    products ||--o{ liked_products : "liked_in"
    students ||--o{ liked_products : "likes"
    products ||--o| product_bookings : "booked_by"
    students ||--o{ orders : "places"
    coupons ||--o{ orders : "applied_to"
    orders ||--o{ order_items : "contains"
    products ||--o{ order_items : "ordered_as"
    products ||--o{ price_offers : "receives"
    students ||--o{ item_requests : "posts"
    item_requests ||--o{ request_responses : "gets"
    students ||--o{ notifications : "receives"
```

### Основные правила ссылочной целостности

| Таблица | Первичный ключ | Ключевые внешние ключи и правила |
|---|---|---|
| `products` | `product_id` | `seller_id -> students(student_id)` (`RESTRICT`), `category_id -> categories(category_id)` (`RESTRICT`) |
| `purchases` | `purchase_id` | `buyer_id -> students(student_id)` (`RESTRICT`), `product_id -> products(product_id)` (`UNIQUE`, `RESTRICT`) |
| `listing_promotions` | `promotion_id` | `product_id -> products(product_id)`, `student_id -> students(student_id)` |
| `cart_items` | `cart_item_id` | `student_id -> students(student_id)` (`CASCADE`), `product_id -> products(product_id)` (`CASCADE`) |
| `orders` | `order_id` | `buyer_id -> students(student_id)` (`RESTRICT`), `coupon_id -> coupons(coupon_id)` (`SET NULL`) |
| `order_items` | `order_item_id` | `order_id -> orders(order_id)` (`CASCADE`), `product_id -> products(product_id)` (`RESTRICT`) |

## 7. Примеры реального кода проекта с объяснениями

Связи и ограничения в `backend/migrations/009_shopping_cart.sql` (модуль корзины, автор Daulet Tanirberdi):

```sql
CREATE TABLE IF NOT EXISTS cart_items (
    cart_item_id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(product_id) ON DELETE CASCADE,
    added_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (student_id, product_id)
);
```

- `UNIQUE (student_id, product_id)` гарантирует на уровне PostgreSQL, что один и тот же товар нельзя добавить в корзину одного студента дважды.
- `ON DELETE CASCADE` автоматически очищает строки корзины при удалении товара или учётной записи.

## 8. Взаимодействие с базой данных

- При покупке товара (`purchases`) ограничение `UNIQUE` на `product_id` гарантирует, что один товар может быть продан только один раз.
- При заказе через корзину (`order_items`) частичный уникальный индекс `idx_order_items_active_product ON order_items(product_id) WHERE item_status <> 'Cancelled'` не даёт двум активным заказам одновременно занять один товар.
- Для финансовых таблиц (`products`, `purchases`, `orders`) используется `ON DELETE RESTRICT`, чтобы исторические сделки нельзя было случайно удалить.

## 9. Примеры использования

- Получение списка таблиц и внешних ключей в локальной БД через `psql`:
  ```sql
  SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name;
  ```

## 10. Инструкция по проверке работоспособности

- Запустить аудит-скрипт `scripts/database_audit.sql` на локальной тестовой базе:
  ```bash
  psql "$TEST_DATABASE_URL" -f scripts/database_audit.sql
  ```

## 11. Известные ограничения

- В миграции `014_orders_offers_coupons_requests.sql` (добавлена командой) созданы 3 индекса (`idx_seller_reviews_purchase_id`, `idx_liked_products_student`, `idx_product_ratings_product`), которые повторяют уже существующие первичные ключи этих таблиц.
- Часть таблиц (`listing_promotions` в миграции `008`) использует `REFERENCES ...` без `ON DELETE CASCADE`, поэтому прямое удаление записи из `products` блокируется базой (в приложении используется мягкое удаление `status = 'Removed'`).

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Почему в `purchases` и `products` используется `ON DELETE RESTRICT`, а в `cart_items` — `ON DELETE CASCADE`?*  
  **Ответ:** `purchases` хранит финансовую историю сделок — её нельзя терять при удалении товара или пользователя, поэтому используется мягкое удаление (`status = 'Removed'`) и `RESTRICT`. Корзина же является временным списком, и её строки можно безопасно удалять каскадно.
- **Вопрос:** *Как база данных защищает от двойной продажи одного товара?*  
  **Ответ:** В таблице `purchases` на столбце `product_id` стоит ограничение `UNIQUE`, а в `complete_purchase()` строка товара предварительно блокируется через `SELECT ... FOR UPDATE`.
