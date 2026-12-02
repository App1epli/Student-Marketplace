# Индексы PostgreSQL (миграция 013)

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ подробно объясняет назначение, структуру и область применения 10 индексов PostgreSQL, добавленных в миграции `backend/migrations/013_database_optimization.sql` (PR #12 / #13), а также правила их безопасного отката.

## 2. Какую проблему решает

Без специализированных индексов PostgreSQL при росте числа товаров, сообщений и жалоб вынужден выполнять полное сканирование таблиц (`Seq Scan`) и дополнительную сортировку в памяти/на диске (`Sort`). Индексы позволяют СУБД сразу находить нужные строки в уже отсортированном виде (`Index Scan`).

## 3. Как работала система до изменений

До миграции `013`:

- в `POSTGRES_SCHEMA` было только 3 базовых индекса (`idx_products_status_category`, `idx_products_seller`, `idx_purchases_purchase_date`);
- не было частичных и составных индексов под сортировку каталога (`ORDER BY price, product_id`), ленту `My listings`, окно `Hot Offers`, переписки в мессенджере и отчёты модерации;
- внешний ключ `messages.sender_id` не был проиндексирован.

## 4. Что было добавлено или улучшено

В миграции `013_database_optimization.sql` добавлено 10 неразрушающих аддитивных индексов (без `CONCURRENTLY`, чтобы миграция корректно выполнялась внутри транзакции `migrate_database()`). Также создан скрипт отката `backend/rollbacks/013_database_optimization.sql`.

## 5. Какие файлы отвечают за реализацию

| Файл | Назначение |
|---|---|
| `backend/migrations/013_database_optimization.sql` | Создание 10 индексов с `CREATE INDEX IF NOT EXISTS` |
| `backend/rollbacks/013_database_optimization.sql` | Удаление 10 индексов и записи из `schema_migrations` |
| `scripts/database_audit.sql` | Скрипт аудита размеров таблиц, индексов и неиспользуемых индексов |
| `tests/test_database_optimization.py` | Статические и PostgreSQL-тесты на транзакционность, откат и паритет |

## 6. Подробное объяснение каждого индекса

| № | Имя индекса | Таблица и столбцы | Какой запрос ускоряет |
|---|---|---|---|
| 1 | `idx_products_available_price_id` | `products(price, product_id) WHERE status = 'Available'` | Частичный индекс для главного каталога без фильтра категории (`ORDER BY price, product_id`) |
| 2 | `idx_products_status_category_price_id` | `products(status, category_id, price, product_id)` | Каталог с фильтром по статусу и категории |
| 3 | `idx_products_seller_listed_desc` | `products(seller_id, listed_at DESC, product_id DESC)` | Вкладка объявлений в профиле продавца |
| 4 | `idx_purchases_date_id_desc` | `purchases(purchase_date DESC, purchase_id DESC)` | Страница истории покупок `/sales` |
| 5 | `idx_listing_promotions_window` | `listing_promotions(expires_at DESC, starts_at, product_id)` | Выборка активных `Hot Offers` по временному окну |
| 6 | `idx_conversations_buyer_id_desc` | `conversations(buyer_id, conversation_id DESC)` | Список диалогов покупателя в мессенджере |
| 7 | `idx_conversations_seller_id_desc` | `conversations(seller_id, conversation_id DESC)` | Список диалогов продавца в мессенджере |
| 8 | `idx_messages_sender_id` | `messages(sender_id)` | Поиск/удаление сообщений по внешнему ключу `sender_id` |
| 9 | `idx_moderation_reports_status_id_desc` | `moderation_reports(status, report_id DESC)` | Панель модератора (список жалоб по статусу) |
| 10 | `idx_moderation_logs_target` | `moderation_logs(target_type, target_id, log_id DESC)` | История аудита по конкретной жалобе |

## 7. Примеры реального кода проекта с объяснениями

Фрагмент из `backend/migrations/013_database_optimization.sql`:

```sql
-- 1. Main catalog listing: WHERE status = 'Available' ORDER BY price, product_id
CREATE INDEX IF NOT EXISTS idx_products_available_price_id
    ON products(price, product_id)
    WHERE status = 'Available';

-- 2. Category-filtered catalog listing: WHERE status = ? AND category_id = ? ORDER BY price, product_id
CREATE INDEX IF NOT EXISTS idx_products_status_category_price_id
    ON products(status, category_id, price, product_id);
```

- **Частичный индекс (`WHERE status = 'Available'`):** включает в себя только доступные товары, поэтому занимает меньше места на диске и в оперативной памяти, чем индекс по всей таблице.
- **Составной индекс с порядком сортировки:** столбцы `(price, product_id)` идут в том же порядке, что и `ORDER BY`, что позволяет избежать отдельного шага `Sort`.

## 8. Взаимодействие с базой данных

- Миграция полностью совместима с транзакционным механизмом `apply_migrations()` в `backend/database.py` (не использует `CREATE INDEX CONCURRENTLY`, который запрещён внутри транзакции PostgreSQL).
- Скрипт отката `backend/rollbacks/013_database_optimization.sql` удаляет ровно те же 10 индексов через `DROP INDEX IF EXISTS` и очищает запись `013_database_optimization.sql` в `schema_migrations`.

## 9. Примеры использования

Проверить, какие индексы реально используются локальной базой после нагрузки:
```bash
psql "$TEST_DATABASE_URL" -f scripts/database_audit.sql
```

## 10. Инструкция по проверке работоспособности

Запустите статические и интеграционные тесты миграции `013`:
```bash
.venv/bin/python -m unittest tests/test_database_optimization.py -v
```

## 11. Известные ограничения

- В тестах `test_database_optimization.py` проверяется наличие и корректность создания/отката индексов, однако на маленьких учебных базах (до нескольких сотен строк) планировщик PostgreSQL может предпочитать `Seq Scan`, так как это быстрее чтения индекса.
- Для подстрочного поиска `ILIKE '%...%'` обычные B-Tree индексы не применяются — для них потребовались бы GIN/GiST индексы с `pg_trgm`, которые на текущем этапе не добавлялись.
- Позже в миграции `014` (добавлена командой) появились 3 дополнительных индекса на таблицы `seller_reviews`, `liked_products` и `product_ratings`, которые дублируют их первичные ключи.

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Почему в миграции `013` не использовался `CREATE INDEX CONCURRENTLY`?*  
  **Ответ:** `migrate_database()` в `backend/database.py` выполняет каждую миграцию внутри транзакции с `pg_advisory_xact_lock`, а PostgreSQL запрещает `CONCURRENTLY` внутри транзакционного блока. Это отдельно проверяется в `test_migration_013_is_additive_transactional_and_non_destructive`.
- **Вопрос:** *Что такое частичный индекс (`Partial Index`) на примере `idx_products_available_price_id`?*  
  **Ответ:** Это индекс с условием `WHERE status = 'Available'`. Проданные и удалённые товары в него не попадают, поэтому индекс компактнее и быстрее обновляется.
