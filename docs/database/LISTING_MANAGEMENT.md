# Управление объявлениями (Listing Management)

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ описывает полный жизненный цикл объявления студента в **Student Marketplace**: публикация товара (`/sell`, `POST /listing`), просмотр своих объявлений (`/my-listings`), редактирование (`/listings/<id>/edit`) и снятие с продажи (`/listings/<id>/delete`).

## 2. Какую проблему решает

Изначально в приложении можно было только создать объявление без удобного личного списка, редактирования цены/описания и безопасного удаления. При этом нельзя просто удалить строку из таблицы `products` через `DELETE`, если товар уже участвовал в сделке, заказах, отзывах или акциях продвижения.

## 3. Как работала система до изменений

- Пользователь мог публиковать товар через форму, но не имел отдельной страницы `/my-listings` для управления своими товарами.
- Не было маршрутов для редактирования названия, описания, категории, цены и состояния товара.
- Не было механизма мягкого удаления (перевода статуса в `'Removed'`) с проверкой прав владельца.

## 4. Что было добавлено или улучшено

В рамках PR #4 (`fb025a6`, автор **Daulet Tanirberdi**) и последующей интеграции с системой заказов/кеширования:

- Добавлена страница `GET /my-listings` со списком всех объявлений текущего авторизованного студента.
- Добавлены маршруты `GET /listings/<id>/edit` и `POST /listings/<id>/edit` с проверкой прав владельца (`seller_id`) и статуса `'Available'`.
- Добавлен маршрут `POST /listings/<id>/delete`, выполняющий мягкое удаление (`status = 'Removed'`) и очищающий активные бронирования.
- Добавлена валидация цены (`Decimal`, до `99999999.99`), длины названия (`<= 120`), состояния (`CONDITIONS`) и обязательная инвалидация кеша (`_cache_invalidate("counts", "catalog_default")`).

## 5. Какие файлы отвечают за реализацию

| Файл | Назначение |
|---|---|
| `backend/app.py` | Маршруты `sell()`, `listing()`, `my_listings()`, `edit_listing()`, `update_listing()`, `delete_listing()` |
| `backend/database.py` | Таблица `products` с `CHECK`-ограничениями по статусу, цене и состоянию |
| `frontend/templates/my_listings.html` | Интерфейс списка объявлений продавца |
| `frontend/templates/edit_listing.html` | Форма редактирования объявления |
| `tests/test_app.py` | Тест `test_listing_management_and_promotions_preserve_ownership` |

## 6. Подробное объяснение принципа работы

```mermaid
stateDiagram-v2
    [*] --> Available: "POST /listing (публикация)"
    Available --> Available: "POST /listings/<id>/edit (редактирование)"
    Available --> Removed: "POST /listings/<id>/delete (мягкое удаление)"
    Available --> Sold: "Покупка товара"
```

1. **Проверка владельца и статуса:** при попытке открыть или изменить чужое объявление, а также проданный или уже снятый товар, SQL-запрос с условиями `WHERE product_id = ? AND seller_id = ? AND status = 'Available' AND NOT EXISTS (SELECT 1 FROM purchases ...)` не находит запись, и сервер возвращает HTTP `404`.
2. **Мягкое удаление (Soft Delete):** вместо `DELETE FROM products` выполняется `UPDATE products SET status = 'Removed'`. Одновременно удаляются активные бронирования из `product_bookings`, чтобы товар больше не числился забронированным.
3. **Инвалидация кеша:** после создания, изменения или удаления объявления сбрасываются ключи кеша `"counts"` и `"catalog_default"`.

## 7. Примеры реального кода проекта с объяснениями

Фрагмент из `backend/app.py` (маршрут `delete_listing`):

```python
@app.post("/listings/<int:product_id>/delete")
@auth.login_required
def delete_listing(product_id):
    user = auth.current_student()

    with connect() as conn:
        result = conn.execute(
            """
            UPDATE products
            SET status = 'Removed'
            WHERE product_id = ?
              AND seller_id = ?
              AND status = 'Available'
              AND NOT EXISTS (SELECT 1 FROM purchases pu WHERE pu.product_id=products.product_id)
            """,
            (product_id, user["student_id"])
        )

        if result.rowcount == 1:
            conn.execute('DELETE FROM product_bookings WHERE product_id=?', (product_id,))
        if result.rowcount == 0:
            return render_template(
                "error.html",
                title="Listing not found",
                message="You cannot remove this listing."
            ), 404

    _cache_invalidate("counts", "catalog_default")
    return redirect(url_for("my_listings", notice="Listing removed"), code=303)
```

- Защита от CSRF обеспечивается глобально через `CSRFProtect(app)`.
- Условие `NOT EXISTS (SELECT 1 FROM purchases ...)` не даёт изменить или удалить товар, по которому уже есть запись о покупке.

## 8. Взаимодействие с базой данных

- `POST /listing`: `INSERT INTO products (...) RETURNING product_id` и сохранение до 3 фотографий в `product_photos`.
- `GET /my-listings`: `SELECT ... FROM products p JOIN categories c ... WHERE p.seller_id = ? ORDER BY p.product_id DESC`.
- `POST /listings/<id>/edit`: `UPDATE products SET ... WHERE product_id = ? AND seller_id = ? AND status = 'Available' ...`.
- `POST /listings/<id>/delete`: `UPDATE products SET status = 'Removed'` + `DELETE FROM product_bookings`.

## 9. Примеры использования

1. Войти в аккаунт студента.
2. Опубликовать товар на `/sell` (например, `"Desk Lamp"`, цена `6000`).
3. Перейти на `/my-listings`, нажать редактирование, изменить цену на `5500` и сохранить.
4. При необходимости нажать удаление — товар перейдёт в статус `'Removed'` и исчезнет из доступного каталога.

## 10. Инструкция по проверке работоспособности

Запустите тест владения и управления объявлениями на локальной тестовой БД:
```bash
.venv/bin/python -m unittest tests.test_app.PostgreSQLTests.test_listing_management_and_promotions_preserve_ownership -v
```

## 11. Известные ограничения

- В интерфейсе `/my-listings` после перевода товара в статус `'Removed'` продавец видит его в архивном статусе; кнопка восстановления в каталоге отсутствует (кроме отдельного сценария с отзывом/восстановлением в тестах профиля `/listing/<id>/restore`).
- Проверка `NOT EXISTS (SELECT 1 FROM purchases ...)` дополнена командой в `backend/profiles.py` для защиты товаров, связанных с многопозиционными заказами (`order_items`).

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Почему при удалении объявления используется `UPDATE status = 'Removed'`, а не `DELETE FROM products`?*  
  **Ответ:** На `products` ссылаются `purchases`, `order_items`, `listing_promotions`, `seller_reviews`. Физическое удаление нарушило бы ссылочную целостность (`ON DELETE RESTRICT`) и уничтожило бы историю сделок.
- **Вопрос:** *Как защищено редактирование чужих объявлений?*  
  **Ответ:** Во-первых, декоратор `@auth.login_required` требует авторизации; во-вторых, сам SQL-запрос фильтрует по `seller_id = user["student_id"]` и возвращает `404`, если запись не принадлежит текущему пользователю.
