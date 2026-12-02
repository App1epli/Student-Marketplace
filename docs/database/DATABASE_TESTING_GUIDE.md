# Руководство по тестированию базы данных

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ содержит пошаговую инструкцию по безопасному запуску модульных и интеграционных PostgreSQL-тестов проекта **Student Marketplace** в локальном изолированном окружении, без риска затронуть рабочую базу Neon.

## 2. Какую проблему решает

Многие тесты проекта работают с реальной СУБД PostgreSQL (проверяют блокировки `FOR UPDATE`, `CHECK`-ограничения, транзакции, миграции, индексы и поиск `ILIKE`). Без чёткой инструкции по настройке `TEST_DATABASE_URL` разработчик может либо пропустить 99+ PostgreSQL-тестов, либо случайно запустить их на рабочей базе.

## 3. Как работала система до изменений

До добавления `tests/test_database_optimization.py` и `tests/test_search.py` в проекте уже существовал механизм изоляции через временные схемы PostgreSQL (`CREATE SCHEMA ...`, `SET search_path TO ...`, `DROP SCHEMA ... CASCADE`), но не было единого руководства по запуску тестов оптимизации, миграций, пула соединений и поиска.

## 4. Что было добавлено или улучшено

- `tests/test_database_optimization.py`: статические проверки миграции `013` и отката, плюс интеграционные PostgreSQL-тесты во временной схеме `loyalty_*`.
- `tests/test_search.py`: 3 модульных и 12 интеграционных PostgreSQL-тестов умного поиска.
- Настоящее руководство описывает, как запускать как обычные тесты (`TEST_DATABASE_URL`), так и ручную проверку пула/кеширования.

## 5. Какие файлы отвечают за реализацию

| Файл | Что тестирует |
|---|---|
| `tests/test_app.py` | Базовые маршруты, управление объявлениями, комиссия, Hot Offers, покупки, конкурентные блокировки |
| `tests/test_database_optimization.py` | Миграция `013`, откат `013`, аудит-скрипты, паритет оптимизированного каталога |
| `tests/test_search.py` | Smart Search (регистр, слова, порядок, релевантность, спецсимволы, SQLi, кириллица, фильтры, кеш) |
| `tests/test_catalog_filters.py` | Валидация цен, состояния товара, сортировки |
| `tests/test_orders_offers_requests.py` | Заказы, купоны, предложения цены, доска запросов (код команды) |
| `tests/test_profiles.py`, `test_loyalty.py`, `test_rbac_messenger_moderation.py`, `test_i18n.py` | Профили, лояльность, RBAC/модерация, переводы |

## 6. Подробное объяснение принципа изоляции тестов

```mermaid
flowchart LR
    A["Запуск unittest с TEST_DATABASE_URL"] --> B["setUpClass(): CREATE SCHEMA test_<uuid>"]
    B --> C["Подмена connect(): SET search_path TO test_<uuid>"]
    C --> D["initialize_database() накатывает 001..015 в изолированную схему"]
    D --> E["Выполнение тестов"]
    E --> F["drop_schema(): DROP SCHEMA test_<uuid> CASCADE"]
```

- Важно: при заданной переменной `TEST_DATABASE_URL` в `backend/database.py` отключается `ThreadedConnectionPool`, а в `backend/app.py` отключается `_CACHE`, чтобы тесты всегда проверяли чистые запросы в БД.
- `tests/test_database_optimization.py` дополнительно проверяет, что `TEST_DATABASE_URL` указывает на `localhost`/`127.0.0.1`/`::1` и имя базы начинается с `loyalty_`.

## 7. Примеры реальных команд запуска

1. **Только модульные тесты (без PostgreSQL):**
   ```bash
   .venv/bin/python -m unittest discover -s tests -v
   ```
   *(PostgreSQL-тесты будут помечены как `skipped 'TEST_DATABASE_URL is not set'`.)*

2. **Полный набор тестов с локальным PostgreSQL:**
   ```bash
   export DATABASE_URL="postgresql://postgres@127.0.0.1:5432/loyalty_test"
   export TEST_DATABASE_URL="postgresql://postgres@127.0.0.1:5432/loyalty_test"

   .venv/bin/python -m unittest discover -s tests -v
   ```

3. **Запуск только тестов оптимизации и поиска:**
   ```bash
   .venv/bin/python -m unittest tests/test_database_optimization.py tests/test_search.py -v
   ```

## 8. Взаимодействие с базой данных

- Каждый тестовый класс создаёт собственную схему `CREATE SCHEMA ...`, поэтому параллельные или повторные запуски не мешают друг другу.
- По завершении `addClassCleanup` удаляет временную схему через `DROP SCHEMA ... CASCADE`.

## 9. Примеры проверки пула соединений и кеширования

Поскольку `TEST_DATABASE_URL` отключает пул и кеш, их можно проверить отдельно на локальной тестовой базе:
```bash
unset TEST_DATABASE_URL
export DATABASE_URL="postgresql://postgres@127.0.0.1:5432/loyalty_test"
.venv/bin/python -c "from backend import database; c = database.connect(); print('Pool active:', c._pool is not None); c.close(); database.close_pools()"
```

## 10. Инструкция по проверке работоспособности

1. Убедитесь, что локальный PostgreSQL запущен (`pg_isready -h 127.0.0.1 -p 5432`).
2. Создайте пустую локальную базу `loyalty_test` (`createdb -h 127.0.0.1 -U postgres loyalty_test`).
3. Запустите полный прогон и убедитесь, что все тесты завершились со статусом `OK` и без `skipped`.

## 11. Известные ограничения

- Тесты `TestDatabaseOptimization` и `SearchPostgreSQLTests` требуют, чтобы в `TEST_DATABASE_URL` был локальный хост (`127.0.0.1` / `localhost`), и намеренно падают при попытке указать облачную БД.
- Если в локальном `.env` прописан адрес облачной БД, экспортируйте `DATABASE_URL` и `TEST_DATABASE_URL` в текущей оболочке перед запуском, чтобы переопределить `.env` (функция `load_env_file()` использует `os.environ.setdefault()`).

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Как вы гарантируете, что тесты случайно не удалят данные из рабочей базы?*  
  **Ответ:** Во-первых, в тестах проверяется локальный хост (`localhost`/`127.0.0.1`) и префикс имени базы `loyalty_`. Во-вторых, все тесты работают внутри временной изолированной схемы `CREATE SCHEMA test_<uuid>`, которая затем удаляется целиком.
- **Вопрос:** *Зачем нужно проверять пул и кеш отдельно от `TEST_DATABASE_URL`?*  
  **Ответ:** Потому что в `backend/database.py` и `backend/app.py` при наличии `TEST_DATABASE_URL` пул и кеш намеренно отключаются, чтобы изоляция схем `SET search_path` не смешивалась между тестами.
