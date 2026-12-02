# Архитектура базы данных PostgreSQL

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ описывает общую архитектуру базы данных PostgreSQL в проекте **Student Marketplace**: как устроено подключение к базе данных, как применяются SQL-миграции (от базовой схемы до `015_notifications.sql`), как работает пул соединений `ThreadedConnectionPool` и как обеспечивается транзакционная целостность данных.

## 2. Какую проблему решает

Веб-приложение Flask должно надёжно работать как локально (на машине студента), так и в serverless-окружении (Vercel + облачный PostgreSQL Neon):

- исключить SQL-инъекции за счёт обязательной параметризации запросов;
- автоматически накатывать изменения схемы через версионированные миграции без ручного вмешательства;
- переиспользовать TCP-соединения к PostgreSQL через пул вместо создания нового подключения на каждый HTTP-запрос;
- изолировать тестовые прогоны и демонстрационный режим лояльности от рабочей базы данных.

## 3. Как работала система до изменений

На ранних этапах проекта:

- использовалась базовая схема `POSTGRES_SCHEMA` с четырьмя основными таблицами (`students`, `categories`, `products`, `purchases`);
- каждое обращение к базе через `connect()` открывало и закрывало отдельное прямое соединение `psycopg2.connect(...)`;
- отсутствовали таблицы монетизации, продвижения, корзины, заказов, уведомлений и индексы под реальные запросы каталога.

## 4. Что было добавлено или улучшено

Совместными усилиями команды и в рамках работы над БД система получила:

- **Слой подключения (`backend/database.py`):** обёртка `DatabaseConnection` с поддержкой контекстного менеджера (`commit` при успехе, `rollback` при ошибке), заменой плейсхолдеров `?` на `%s` и возвратом курсора `DictCursor`.
- **Пул соединений (добавлен командой в PR #14):** `ThreadedConnectionPool(1, 4, ...)` в `_get_pool()` с проверкой закрытых соединений (`raw.closed`) и функцией `close_pools()`.
- **Версионированные миграции:** таблица `schema_migrations` и 16 SQL-файлов в `backend/migrations/` (`001`–`015`, включая две миграции с номером `007`).
- **Оптимизация (вклад Daulet Tanirberdi, PR #12/#13):** миграция `013_database_optimization.sql` с 10 индексами и скрипт отката `backend/rollbacks/013_database_optimization.sql`.

## 5. Какие файлы отвечают за реализацию

| Файл | Назначение |
|---|---|
| `backend/database.py` | Подключение, `ThreadedConnectionPool`, `DatabaseConnection`, `apply_migrations()`, `initialize_database()`, `migrate_database()` |
| `backend/migrations/*.sql` | Последовательные SQL-миграции схемы (от `001_demo_payments.sql` до `015_notifications.sql`) |
| `backend/rollbacks/*.sql` | Скрипты отката миграций (в т.ч. `013_database_optimization.sql` и `014_orders_offers_coupons_requests.sql`) |
| `backend/app.py` | Эндпоинт `/api/health`, проверяющий подключение к БД и отсутствие неприменённых миграций |

## 6. Подробное объяснение принципа работы

```mermaid
flowchart LR
    A["HTTP-запрос в Flask (backend/app.py)"] --> B["with connect() as conn"]
    B --> C{"TEST_DATABASE_URL или LOYALTY_DEMO_MODE?"}
    C -- "Да" --> D["Прямое соединение psycopg2.connect()"]
    C -- "Нет" --> E["ThreadedConnectionPool(1, 4)"]
    E --> F["DatabaseConnection.execute(sql, params)"]
    D --> F
    F --> G{"Завершение блока with"}
    G -- "Без исключений" --> H["conn.commit() + возврат в пул"]
    G -- "Ошибка" --> I["conn.rollback() + возврат в пул"]
```

1. При вызове `connect()` проверяется `LOYALTY_DEMO_MODE=1` (если включён, разрешается только локальная база `loyalty_*` на `127.0.0.1`/`localhost`).
2. В обычном режиме работы берётся соединение из `ThreadedConnectionPool` (от 1 до 4 соединений на процесс). Если соединение оказалось закрытым, оно заменяется новым.
3. Все запросы выполняются через `DatabaseConnection.execute()`, который заменяет `?` на `%s` и передаёт параметры отдельно от SQL-текста.
4. Миграции запускаются явно через `migrate_database()` или `initialize_database()` с транзакционной блокировкой `pg_advisory_xact_lock(87421931)`, чтобы два процесса не накатывали схему одновременно.

## 7. Примеры реального кода проекта с объяснениями

Фрагмент из `backend/database.py` (контекстный менеджер и пул соединений):

```python
class DatabaseConnection:
    def execute(self, statement: str, params=()):
        statement = statement.replace("?", "%s")
        cursor = self.raw.cursor(cursor_factory=DictCursor)
        cursor.execute(statement, params)
        return cursor

    def __exit__(self, exc_type, exc, traceback):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
```

- `statement.replace("?", "%s")` позволяет писать единообразный SQL с `?`, при этом значения всегда передаются драйверу `psycopg2` как `params` (защита от SQL-инъекций).
- `__exit__` гарантирует, что транзакция никогда не останется «висеть» незавершённой: при любом исключении выполняется `rollback()`, а `close()` возвращает соединение в пул.

## 8. Взаимодействие с базой данных

- **Инициализация схемы:** `POSTGRES_SCHEMA` создаёт базовые таблицы (`students`, `categories`, `products`, `purchases`) с `CHECK`-ограничениями и внешними ключами.
- **Применение миграций (`apply_migrations`):** проверяет таблицу `schema_migrations`, применяет только отсутствующие `.sql`-файлы в алфавитном порядке и записывает их имя в `schema_migrations`.
- **Health-check (`/api/health`):** сравнивает список файлов в `backend/migrations/*.sql` со строками в `schema_migrations`. Если есть неприменённые миграции, возвращает HTTP `503` со статусом `migration_required`.

## 9. Примеры использования

- Проверка состояния БД и миграций через API: `GET /api/health`.
- Безопасное выполнение транзакции в маршруте:
  ```python
  with connect() as conn:
      row = conn.execute("SELECT product_id, price FROM products WHERE product_id = ?", (product_id,)).fetchone()
  ```

## 10. Инструкция по проверке работоспособности

1. Укажите `DATABASE_URL` на локальный экземпляр PostgreSQL.
2. Запустите приложение (`python app.py`) и откройте `/api/health` — ответ должен быть `{"status": "ok", "database": "ok"}`.
3. Для проверки пула и миграций запустите локальные тесты с `TEST_DATABASE_URL`:
   ```bash
   .venv/bin/python -m unittest tests/test_database_optimization.py -v
   ```

## 11. Известные ограничения

- В `backend/migrations/` присутствуют два файла с префиксом `007_` (`007_rbac_moderation.sql` и `007_seller_commission.sql`). Оба применяются корректно, так как `apply_migrations()` отслеживает полное имя файла.
- `ThreadedConnectionPool` ограничен максимумом в 4 соединения на процесс (`maxconn=4`), что рассчитано на учебную нагрузку и serverless-воркеры, но при высокой конкурентности может потребовать внешнего пулера (например, Neon pooler).
- В обычных тестах с `TEST_DATABASE_URL` пул намеренно отключается для изоляции временных схем.

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Зачем нужна блокировка `pg_advisory_xact_lock(87421931)` при миграциях?*  
  **Ответ:** Она предотвращает состояние гонки (race condition), если два процесса одновременно запускают `initialize_database()` или `migrate_database()`. Второй процесс ждёт завершения транзакции первого и видит уже применённые записи в `schema_migrations`.
- **Вопрос:** *Почему в SQL-запросах используется `?`, если `psycopg2` работает с `%s`?*  
  **Ответ:** Это единая обёртка в `DatabaseConnection.execute()`, которая упрощает чтение SQL-запросов и при этом передаёт параметры отдельно от текста запроса через `cursor.execute(statement, params)`.
- **Вопрос:** *Как устроена изоляция тестов от рабочей базы?*  
  **Ответ:** В тестах создаётся временная схема PostgreSQL (`CREATE SCHEMA ...`), выставляется `SET search_path TO ...`, а после завершения тестов схема удаляется через `DROP SCHEMA ... CASCADE`.
