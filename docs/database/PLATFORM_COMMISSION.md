# Расчёт комиссии платформы и дохода продавца

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ описывает бизнес-логику расчёта **комиссии платформы (3%)** и **чистого дохода продавца (97%)** при оформлении покупки товара в Student Marketplace, а также хранение этих сумм в таблице `purchases` с проверкой целостности на уровне PostgreSQL.

## 2. Какую проблему решает

Без точного финансового расчёта на стороне сервера и базы данных:

- цена для покупателя и выплата продавцу могли бы расходиться из-за округлений `float`;
- в базе отсутствовали поля для учёта комиссии маркетплейса;
- нельзя было гарантировать на уровне СУБД, что `seller_payout + platform_fee = agreed_price`.

## 3. Как работала система до изменений

До добавления PR #5 (`38b2a66`):

- таблица `purchases` хранила только `agreed_price`;
- продавец формально получал 100% цены, а комиссия платформы не рассчитывалась и не сохранялась;
- отсутствовала предварительная калькуляция комиссии на странице создания объявления `/sell`.

## 4. Что было добавлено или улучшено

Вклад **Daulet Tanirberdi**:

- В `backend/payments.py` задана константа `COMMISSION_RATE = Decimal("0.03")` (3%) и функция `calculate_seller_amounts(price)` с банковским/бухгалтерским округлением `ROUND_HALF_UP` до 2 знаков после запятой (`Decimal("0.01")`).
- В `backend/migrations/007_seller_commission.sql` в таблицу `purchases` добавлены столбцы `platform_fee`, `seller_payout`, `commission_rate` и `CHECK`-ограничение `seller_amounts_consistent` (`seller_payout + platform_fee = agreed_price`).
- На странице `/sell` передаётся `commission_rate=COMMISSION_RATE` для отображения расчёта продавцу до публикации товара.

## 5. Какие файлы отвечают за реализацию

| Файл | Назначение |
|---|---|
| `backend/payments.py` | Константа `COMMISSION_RATE`, функция `calculate_seller_amounts()`, запись в `complete_purchase()` |
| `backend/migrations/007_seller_commission.sql` | Схема новых столбцов и `CHECK`-ограничения в `purchases` |
| `backend/app.py` | Передача `commission_rate` на страницу `/sell` и отображение в чеке |
| `tests/test_app.py` | Тест `test_seller_commission_keeps_buyer_total_unchanged` |

## 6. Подробное объяснение принципа работы

```mermaid
flowchart LR
    A["Цена товара (price / final_price)"] --> B["Decimal(str(price))"]
    B --> C["platform_fee = (price * 0.03) с ROUND_HALF_UP до 0.01"]
    B --> D["seller_payout = price - platform_fee"]
    C --> E["INSERT INTO purchases (...)"]
    D --> E
    E --> F["PostgreSQL CHECK: seller_payout + platform_fee = agreed_price"]
```

Ключевые принципы:

1. **Покупатель не переплачивает:** комиссия удерживается из цены товара, поэтому итоговая сумма `agreed_price` для покупателя не увеличивается.
2. **Точная арифметика `Decimal`:** вычисления выполняются в типе `Decimal`, что исключает ошибки двоичной плавающей точки (`0.1 + 0.2 != 0.3`).
3. **Защита от расхождений в БД:** `seller_payout` вычисляется как `price - fee`, поэтому сумма `seller_payout + platform_fee` всегда строго равна `agreed_price`.

## 7. Примеры реального кода проекта с объяснениями

Фрагмент из `backend/payments.py`:

```python
COMMISSION_RATE = Decimal("0.03")


def calculate_seller_amounts(price):
    price = Decimal(str(price))

    fee = (price * COMMISSION_RATE).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )

    seller_payout = price - fee

    return fee, seller_payout
```

- Если цена товара равна `1234.50 ₸`:
  - `1234.50 * 0.03 = 37.035` -> округляется с `ROUND_HALF_UP` до `37.04 ₸` (`platform_fee`).
  - `seller_payout = 1234.50 - 37.04 = 1197.46 ₸`.
  - `1197.46 + 37.04 = 1234.50 ₸` — инвариант выполнен.

## 8. Взаимодействие с базой данных

Фрагмент из `backend/migrations/007_seller_commission.sql`:

```sql
ALTER TABLE purchases ADD COLUMN platform_fee NUMERIC(10,2) NOT NULL DEFAULT 0 CHECK (platform_fee >= 0);
ALTER TABLE purchases ADD COLUMN seller_payout NUMERIC(10,2);
ALTER TABLE purchases ADD COLUMN commission_rate NUMERIC(5,4) NOT NULL DEFAULT 0;

UPDATE purchases SET seller_payout = agreed_price WHERE seller_payout IS NULL;

ALTER TABLE purchases ALTER COLUMN seller_payout SET NOT NULL;
ALTER TABLE purchases ADD CONSTRAINT seller_payout_nonnegative CHECK (seller_payout >= 0);
ALTER TABLE purchases ADD CONSTRAINT seller_amounts_consistent CHECK (seller_payout + platform_fee = agreed_price);
```

- Старые записи `purchases` при миграции автоматически получают `seller_payout = agreed_price` и `platform_fee = 0`, поэтому ограничение `seller_amounts_consistent` не нарушается.

## 9. Примеры использования

- При покупке товара за `5000.00 ₸`: покупатель платит `5000.00 ₸`, комиссия платформы составляет `150.00 ₸` (`3%`), выплата продавцу — `4850.00 ₸`.
- Если покупатель договорился с продавцом о скидке через Price Offers (добавлено командой в PR #14), комиссия рассчитывается от согласованной цены `final_price`.

## 10. Инструкция по проверке работоспособности

Запустите тест комиссии на локальной тестовой БД:
```bash
.venv/bin/python -m unittest tests.test_app.PostgreSQLTests.test_seller_commission_keeps_buyer_total_unchanged -v
```

## 11. Известные ограничения

- Ставка комиссии `COMMISSION_RATE = Decimal("0.03")` задана в коде как единая ставка для всех категорий (индивидуальные тарифы по категориям не предусмотрены).
- Комиссия рассчитывается в рамках одиночной покупки (`purchases` / `complete_purchase()`); в таблице многопозиционных заказов `order_items` (PR #14, функционал команды) комиссия отдельно не хранится.

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Почему для денег используется `Decimal` и `NUMERIC(10,2)`, а не `float`?*  
  **Ответ:** Числа с плавающей точкой (`float`) дают погрешности округления в двоичной системе. `Decimal` в Python и `NUMERIC(10,2)` в PostgreSQL хранят точные десятичные значения до копеек/тиынов.
- **Вопрос:** *Что произойдёт, если кто-то попытается записать в `purchases` несогласованные суммы напрямую через SQL?*  
  **Ответ:** PostgreSQL отклонит операцию с ошибкой нарушения `CHECK`-ограничения `seller_amounts_consistent`.
