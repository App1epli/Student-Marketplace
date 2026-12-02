# Оптимизация SQL-запросов (до и после)

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ объясняет оптимизацию главного SQL-запроса каталога (`catalog()` в `backend/app.py`): переход от коррелированного подзапроса (N+1 вычислений) к однократному агрегированному подзапросу через `GROUP BY` и `LEFT JOIN` (вклад Daulet Tanirberdi, PR #12), а также последующее развитие командой через `LEFT JOIN LATERAL` (PR #14).

## 2. Какую проблему решает

При росте количества товаров и отзывов в каталоге старый SQL-запрос выполнял тяжёлый коррелированный подзапрос по таблицам `seller_reviews -> purchases -> products` **отдельно для каждой строки** товара. На 10 000 товаров это приводило к многократному пересчёту рейтинга одного и того же продавца и падению производительности до ~8 секунд.

## 3. Как работала система до изменений

До PR #12 (`bfaf436`) рейтинг продавца (`rating` и `review_count`) вычислялся в `SELECT` через два отдельных коррелированных подзапроса:

- для каждой строки `products p` PostgreSQL заново соединял `seller_reviews`, `purchases` и `products pr`, фильтровал завершённые сделки и считал `AVG(rv.stars)` и `COUNT(*)`.

## 4. Что было добавлено или улучшено

1. **Оптимизация Daulet Tanirberdi (PR #12, `bfaf436`):**
   - Два коррелированных подзапроса рейтинга продавца заменены на один предвычисленный подзапрос `sr` с `GROUP BY pr.seller_id`, подключённый через `LEFT JOIN sr ON sr.seller_id = s.student_id`.
   - Это позволило вычислить рейтинг каждого продавца **один раз** за запрос вместо повторения для каждого товара.
2. **Дальнейшее развитие командой (PR #14, `9cef70f`):**
   - Оставшиеся коррелированные подзапросы в `SELECT` (фото товара `product_photos`, лайки `liked_products`, бронирования `product_bookings`, рейтинги товара `product_ratings`) были также переведены на `LEFT JOIN LATERAL (...) ON TRUE` и агрегированный `LEFT JOIN`.

## 5. Какие файлы отвечают за реализацию

| Файл | Назначение |
|---|---|
| `backend/app.py` | Функция `catalog()` с оптимизированным SQL-запросом |
| `scripts/database_explain_benchmarks.sql` | Запросы `EXPLAIN (ANALYZE, BUFFERS)` для анализа планов выполнения |
| `tests/test_database_optimization.py` | Тест паритета результатов и отсутствия дублей/пропусков |

## 6. Подробное объяснение принципа работы

```mermaid
flowchart LR
    subgraph "До оптимизации (коррелированные подзапросы)"
        P1["Каждый товар p (N строк)"] --> Q1["Повторный JOIN seller_reviews + purchases + products"]
        P1 --> Q2["Второй повторный JOIN для COUNT(*)"]
    end
    subgraph "После оптимизации (GROUP BY + LEFT JOIN)"
        SR["Подзапрос sr: один проход + GROUP BY pr.seller_id"] --> LJ["LEFT JOIN sr ON sr.seller_id = s.student_id"]
        P2["Товары p"] --> LJ
    end
```

Почему `GROUP BY` + `LEFT JOIN` быстрее коррелированного подзапроса:

- При 10 000 товаров и 500 продавцах коррелированный подзапрос может запускаться тысячи раз.
- С `LEFT JOIN (...) sr ON sr.seller_id = s.student_id` PostgreSQL один раз агрегирует `seller_reviews` по `seller_id` и затем быстро соединяет результат (через Hash Join).
- `LEFT JOIN` (а не `INNER JOIN`) обязателен, чтобы продавцы без единого отзыва не исчезли из каталога (`COALESCE(sr.review_count, 0)`).

## 7. Примеры реального кода проекта с объяснениями

Актуальный фрагмент из `catalog()` в `backend/app.py` (включая `sr` через `GROUP BY` + `LEFT JOIN` и `LEFT JOIN LATERAL` команды):

```sql
LEFT JOIN LATERAL (
    SELECT photo_id FROM product_photos
    WHERE product_id=p.product_id ORDER BY position, photo_id LIMIT 1
) ph ON TRUE
LEFT JOIN liked_products lp ON lp.product_id=p.product_id AND lp.student_id=?
LEFT JOIN LATERAL (
    SELECT student_id, expires_at FROM product_bookings
    WHERE product_id=p.product_id AND expires_at>CURRENT_TIMESTAMP LIMIT 1
) pb ON TRUE
LEFT JOIN (
    SELECT product_id, ROUND(AVG(stars),1) AS product_rating, COUNT(*) AS product_rating_count
    FROM product_ratings GROUP BY product_id
) prat ON prat.product_id=p.product_id
LEFT JOIN product_ratings myr ON myr.product_id=p.product_id AND myr.student_id=?
LEFT JOIN (
    SELECT pr.seller_id,
           ROUND(AVG(rv.stars), 1) AS rating,
           COUNT(*) AS review_count
    FROM seller_reviews rv
    JOIN purchases pu ON pu.purchase_id=rv.purchase_id
    JOIN products pr ON pr.product_id=pu.product_id
    WHERE {profiles.completed_sql(product='pr')}
    GROUP BY pr.seller_id
) sr ON sr.seller_id=s.student_id
```

- Секция `sr` сохранена без изменений при всех последующих обновлениях, включая интеграцию Smart Search.

## 8. Взаимодействие с базой данных

- Оптимизация затрагивает только чтение каталога (`SELECT` в `catalog()`).
- Логика фильтрации завершённых сделок берётся из `profiles.completed_sql(product='pr')`, поэтому рейтинги продавца в каталоге полностью совпадают с профилем продавца.

## 9. Примеры использования

Анализ плана выполнения запроса каталога в локальной БД:
```bash
psql "$TEST_DATABASE_URL" -f scripts/database_explain_benchmarks.sql
```

## 10. Инструкция по проверке работоспособности

Тест `test_catalog_query_parity_and_performance` в `tests/test_database_optimization.py` сравнивает результаты старого и оптимизированного SQL-запроса, проверяя точное совпадение возвращаемых строк:
```bash
.venv/bin/python -m unittest tests/test_database_optimization.py -v
```

## 11. Известные ограничения

- В каталоге на данный момент нет постраничной пагинации (`LIMIT` / `OFFSET` или keyset pagination), поэтому при росте базы до десятков тысяч доступных товаров запрос всё равно возвращает все подходящие строки.
- Агрегация `sr` и `prat` сканирует отзывы при каждом промахе кеша `_CACHE`.

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *В чём разница между `LEFT JOIN` и `INNER JOIN` при подключении рейтингов продавца?*  
  **Ответ:** При `INNER JOIN` новые продавцы, у которых ещё нет отзывов, полностью пропали бы из каталога. `LEFT JOIN` сохраняет все товары и подставляет `NULL` для `rating` и `0` через `COALESCE(sr.review_count, 0)`.
- **Вопрос:** *Как вы убедились, что новый SQL-запрос возвращает те же данные, что и старый?*  
  **Ответ:** Мы сравнили результаты обоих запросов на одинаковом наборе из 10 000 товаров (оба вернули 7 000 доступных записей без пропусков и расхождений) и закрепили это тестом паритета в `tests/test_database_optimization.py`.
