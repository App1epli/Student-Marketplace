# Механизм платного продвижения товаров (Hot Offers)

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ описывает бизнес-логику и структуру данных механизма **Hot Offers** — платного (демонстрационного) продвижения объявлений студентов, которое выводит активные продвигаемые товары в специальный блок на главной странице каталога.

## 2. Какую проблему решает

В общем каталоге товары сортируются по цене или релевантности, и новые или срочные объявления могут остаться незамеченными. Механизм Hot Offers позволяет продавцу выделить своё объявление на 1, 3 или 7 дней, а платформе — получить дополнительную модель монетизации.

## 3. Как работала система до изменений

- На главной странице каталога отображалась только общая сетка товаров без выделенного блока продвижения.
- В базе данных не было таблицы для хранения сроков действия и тарифов продвижения.

## 4. Что было добавлено или улучшено

В рамках PR #5 (`38b2a66`, автор **Daulet Tanirberdi**):

- Создана таблица `listing_promotions` в миграции `008_hot_offers.sql`.
- Заданы тарифные планы `PROMOTION_PLANS`: `1 день — 200.00 ₸`, `3 дня — 500.00 ₸`, `7 дней — 900.00 ₸`.
- Реализованы маршруты `GET /listings/<id>/promote` и `POST /listings/<id>/promote` с проверкой прав владельца, блокировкой `FOR UPDATE` и защитой от повторного активного продвижения (HTTP `409`).
- В `catalog()` добавлена выборка `hot_offers` (до 6 активных продвигаемых товаров со статусом `'Available'`), оптимизированная позже индексом `idx_listing_promotions_window` (`013_database_optimization.sql`) и `LEFT JOIN LATERAL` для фото (командой).

## 5. Какие файлы отвечают за реализацию

| Файл | Назначение |
|---|---|
| `backend/migrations/008_hot_offers.sql` | Таблица `listing_promotions` и индекс `idx_hot_offers_active` |
| `backend/migrations/013_database_optimization.sql` | Индекс `idx_listing_promotions_window` под окно `expires_at > CURRENT_TIMESTAMP` |
| `backend/app.py` | `PROMOTION_PLANS`, `promote_listing()`, `confirm_promotion()`, выборка `hot_offers` в `catalog()` |
| `frontend/templates/promote_listing.html` | Страница выбора тарифа продвижения |
| `frontend/templates/catalog.html` | Отображение блока `Hot Offers` (скрывается при активных фильтрах) |
| `tests/test_app.py` | Проверка продвижения в `test_listing_management_and_promotions_preserve_ownership` |

## 6. Подробное объяснение принципа работы

```mermaid
flowchart TD
    A["Продавец открывает /listings/<id>/promote"] --> B{"Владелец и status = 'Available'?"}
    B -- "Нет" --> C["HTTP 404"]
    B -- "Да" --> D["Выбор тарифа (1, 3 или 7 дней)"]
    D --> E["POST /listings/<id>/promote + SELECT ... FOR UPDATE"]
    E --> F{"Есть активное продвижение (expires_at > now)?"}
    F -- "Да" --> G["HTTP 409 Conflict"]
    F -- "Нет" --> H["INSERT INTO listing_promotions (expires_at = now + N days)"]
    H --> I["Товар появляется в блоке Hot Offers на /"]
```

1. **Защита от двойного продвижения:** перед вставкой записи строка товара блокируется через `FOR UPDATE`, затем проверяется наличие активной записи (`expires_at > CURRENT_TIMESTAMP`). При повторной попытке возвращается HTTP `409`.
2. **Отображение в каталоге:** запрос `hot_offers` выбирает до 6 доступных товаров, у которых `lp.starts_at <= CURRENT_TIMESTAMP AND lp.expires_at > CURRENT_TIMESTAMP`. При активных фильтрах поиска команда скрыла блок `hot_offers` (`if hot_offers and not filters_active`), чтобы не отвлекать от отфильтрованных результатов.

## 7. Примеры реального кода проекта с объяснениями

Фрагмент из `backend/app.py`:

```python
PROMOTION_PLANS = {
    1: Decimal("200.00"),
    3: Decimal("500.00"),
    7: Decimal("900.00")
}
```

Проверка активного продвижения и вставка записи в `confirm_promotion()`:

```python
active = conn.execute(
    """
    SELECT 1
    FROM listing_promotions
    WHERE product_id = ?
      AND expires_at > CURRENT_TIMESTAMP
    LIMIT 1
    """,
    (product_id,)
).fetchone()

if active:
    return render_template("error.html", title="Promotion unavailable", message="This listing is already promoted"), 409
```

- Стоимость тарифа берётся строго из серверного словаря `PROMOTION_PLANS[days]`, а не из формы пользователя, что исключает подмену цены.

## 8. Взаимодействие с базой данных

В `backend/migrations/008_hot_offers.sql`:

- `duration_days INTEGER NOT NULL CHECK (duration_days IN (1, 3, 7))`
- `demo_price NUMERIC(10,2) NOT NULL CHECK (demo_price > 0)`
- `CHECK (expires_at > starts_at)`
- Индексы: `idx_hot_offers_active (product_id, expires_at)` и `idx_listing_promotions_window (expires_at DESC, starts_at, product_id)`.

## 9. Примеры использования

1. Авторизоваться как продавец товара.
2. Открыть `/my-listings` и перейти к продвижению товара (`/listings/<id>/promote`).
3. Выбрать тариф (например, 1 день за `200.00 ₸`) и подтвердить.
4. Вернуться на `/` — товар отобразится в секции **Hot Offers**.

## 10. Инструкция по проверке работоспособности

Запустите тест, проверяющий права доступа, активацию продвижения, отказ при дубле (`409`) и отображение в каталоге:
```bash
.venv/bin/python -m unittest tests.test_app.PostgreSQLTests.test_listing_management_and_promotions_preserve_ownership -v
```

## 11. Известные ограничения

- Оплата продвижения демонстрационная (`demo_payment_status = 'Demo paid'`), реальный платёжный шлюз не подключён.
- Выборка `hot_offers` кешируется на 60 секунд в `_CACHE` (`_cache_get("hot_offers")`), поэтому в рабочем режиме с кешем новое продвижение может появиться в блоке с задержкой до 60 секунд (при желании легко добавить инвалидацию `"hot_offers"` в `confirm_promotion()`).

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Как предотвращается ситуация, когда продавец нажимает кнопку оплаты продвижения дважды одновременно?*  
  **Ответ:** Внутри транзакции строка товара блокируется через `SELECT ... FOR UPDATE`, затем проверяется наличие активной записи в `listing_promotions`. Второй запрос получит HTTP `409 Conflict`.
- **Вопрос:** *Могут ли в Hot Offers попасть уже проданные товары?*  
  **Ответ:** Нет, в запросе выборки стоит явный фильтр `WHERE p.status = 'Available'`.
