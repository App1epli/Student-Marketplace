# Student Marketplace

Учебный маркетплейс на Flask и PostgreSQL: каталог, поиск, фильтры, публикация товаров и история покупок. Интерфейс доступен на казахском, русском и английском.

## Локальная интеграция команды

Фронтенд объединён с обновлениями `origin/main` (`27d2961`): корзина, избранное, бронирование на 24 часа, редактирование и снятие объявлений, демо-продвижение, комиссия продавца и фильтры покупок. RBAC, модерация, мессенджер и KZ/RU/EN сохранены. Форма публикации открывается на `/sell`, управление объявлениями — на `/my-listings`.

Каталог использует четыре колонки на широком экране и две на телефоне. Для объявлений без загруженного фото есть локальные образцы; реальные фотографии имеют приоритет. Авторы и лицензии доступны на `/photo-credits`.

Для проверки всех интеграционных сценариев: `python scripts/check_integration.py`. Скрипт требует явно заданную `TEST_DATABASE_URL` отдельной тестовой базы и не использует рабочую базу как запасной вариант; тесты работают в отдельных случайных схемах и удаляют только свои тестовые схемы. Для обновления рабочей схемы используйте только `python -m backend.app --migrate-db`, без `--init-db` и повторного наполнения.

Подробный отчёт об изменениях и проверках: [docs/INTEGRATION_REPORT.md](docs/INTEGRATION_REPORT.md).

## Язык интерфейса

Переключатель **KZ / RU / EN** в верхней панели меняет язык интерфейса на всех страницах. Выбор сохраняется в cookie на год и действует после переходов, перезагрузки и выхода из аккаунта. По умолчанию выбран английский. Текущая страница, фильтры каталога и якорь сохраняются при переключении.

Переводы находятся в `backend/locales/kk.json` и `backend/locales/ru.json`; ключами служат английские тексты. Для новых надписей используйте `_("English source")` в Jinja. Для сообщений в JavaScript — `window.marketplaceTranslate(...)` и добавьте ключ в `CLIENT_MESSAGES` в `backend/i18n.py`. Названия товаров, описания, имена, отзывы и сообщения студентов отображаются в исходном виде. Миграция базы данных не требуется.

## Бронирование и избранное

- **♡ Like / ♥ Liked** сохраняет товар в личный список. Повторное нажатие убирает его. Избранное хранится в Neon и доступно после входа с другого устройства; сохранённые проданные товары остаются в списке с актуальным статусом.
- **Bookings → Book for 24 hours** удерживает доступный товар на 24 часа без оплаты. Бронировать своё объявление нельзя. Активную бронь может отменить покупатель или продавец; при снятии объявления с продажи бронь также отменяется.
- До истечения брони купить товар может только вошедший в аккаунт владелец брони. Проверка выполняется в транзакции вместе с блокировкой товара; подмена учебного покупателя в форме её не обходит. Успешная покупка снимает бронь. Просроченная бронь автоматически перестаёт действовать без отдельного фонового процесса.
- Новые таблицы добавляет миграция `010_bookings_likes.sql`. Она не меняет существующие товары и покупки.

Сборка Vercel проверяет импорт приложения и копирует статические файлы, но не применяет миграции. Миграции выполняются отдельным явно согласованным шагом перед публикацией через `python -m backend.app --migrate-db` с проверенным `DATABASE_URL_UNPOOLED` нужного окружения. Повторный запуск пропускает уже применённые файлы. Локальные проверки бонусов выполняются только в отдельной базе; см. [инструкцию](docs/loyalty-rewards-system.md).

Ошибка «Database unavailable» может означать несовпадение схемы, даже если PostgreSQL доступен. `/api/health` теперь возвращает `database: connected, schema: migration_required`, если приложению не хватает миграций. В журнале сохраняются тип ошибки и SQLSTATE без паролей и SQL-запросов. Перед публикацией оператор должен отдельно проверить применение миграций и результат `/api/health`; сборка больше не изменяет базу автоматически.

## Оформление, фотографии и рейтинг

Фронтенд переработан в теме **Plum & Apricot**: тёплый светлый фон, сливовые кнопки, фото в главном баннере, боковая навигация и карточки товаров. Интерфейс подключён к существующим данным и маршрутам Flask. Иконки, фото и шрифты хранятся локально. Принципы реализации: [docs/STITCH_DESIGN.md](docs/STITCH_DESIGN.md).

После входа можно опубликовать объявление с 1–3 фотографиями (фото необязательны). Форматы JPG/PNG/WebP, до 1 MB каждый, до 16 мегапикселей. Изображения проверяются и преобразуются в JPEG без EXIF, сохраняются в PostgreSQL и доступны после перезапуска Vercel. Для небольшого учебного проекта отдельное файловое хранилище не требуется. Для большого каталога лучше перейти на объектное хранилище.

На карточке и странице товара показан средний рейтинг продавца. В **Purchases & ratings** вошедший покупатель может оценить свою покупку от 1 до 5 звёзд и оставить комментарий. Одна покупка даёт один отзыв; его можно обновить. Чужую покупку оценить нельзя.

Отдельно у каждого товара есть **Product rating**: пять кликабельных звёзд в каталоге и на странице товара. После входа можно оценить любой товар без покупки, включая проданные и снятые с продажи (выберите фильтр All listings). Один аккаунт даёт одну оценку товару; повторное нажатие обновляет оценку и среднее значение.

В **My listings** владелец может нажать **Withdraw from sale**, чтобы снять доступный товар с продажи. Он перестаёт отображаться среди Available и становится недоступен для покупки. Кнопка **List for sale again** возвращает его в каталог. Уже завершённые покупки и демо-оплаты этой операцией не отменяются; попытка изменить купленный товар отклоняется. Изменение статуса выполняется с блокировкой строки товара, общей с процессом покупки.

Эти функции требуют миграции `006_product_ratings.sql` через `python -m backend.app --migrate-db`.

Перед публикацией выполнить `python -m backend.app --migrate-db`: миграция `005_photos_reviews.sql` добавляет таблицы фото и отзывов без изменения старых покупок.

## Исправления запуска Vercel

Приложение больше не падает при импорте без `SECRET_KEY`. Если переменная не задана, создаётся криптографически случайный постоянный ключ в закрытой таблице `application_settings` PostgreSQL. Все экземпляры используют один ключ; CSRF и подписанные сессии остаются включены. Явный `SECRET_KEY` из окружения имеет приоритет. При смене ключа пользователям потребуется войти заново.

`uv.lock` обновлён с Flask-WTF и Pillow. Сборка `scripts/build_static.py` проверяет импорт приложения, чтобы отсутствие зависимостей обнаруживалось до публикации. Загрузка ограничена 3 MB плюс поля формы; временные файлы Vercel для хранения фотографий не используются.

## Демо-оплата

Кнопка **Buy this item** открывает checkout без логина: выбор учебного покупателя, демо-карта, демо-перевод или наличные при встрече. Есть успешная оплата, тестовый отказ с повторной попыткой, отмена, демо-чек с печатью и статус в истории. Реальные деньги не списываются, вводить реквизиты карты не нужно.

Для существующей базы перед деплоем новой версии выполните `python -m backend.app --migrate-db`. Команда добавляет поля оплаты и сохраняет старые данные. Для пустой базы достаточно обычного `--init-db`.

Подробности, сценарий демонстрации и точка подключения будущего логина: [docs/PAYMENTS.md](docs/PAYMENTS.md).

## Учётные записи и сообщения

Студенты регистрируются по email и паролю (`/register`, `/login`); пароль хранится хэшем в таблице `student_credentials` (миграция `003`). Email, уже привязанный к существующей записи `students`, нельзя занять без проверки владения — такая регистрация отклоняется, доступ выдаёт администратор. Каталог и checkout остаются публичными; переписка (`/messages`) доступна только авторизованным участникам диалога.

Сессии Flask подписываются явным `SECRET_KEY` из окружения или постоянным случайным ключом из PostgreSQL. Все изменяющие состояние формы и JSON-запросы защищены CSRF-токеном (Flask-WTF): в HTML-формах скрытое поле `csrf_token`, в fetch-запросах заголовок `X-CSRFToken` из `<meta name="csrf-token">`.

## Архитектура и безопасность

Описание архитектуры Flask/PostgreSQL, защиты от SQL Injection, ограничений базы данных, авторизации и транзакций покупки: [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md).

## Структура

```text
frontend/
  templates/        # HTML-шаблоны Jinja: каталог, форма, история, ошибки
  static/styles.css # Стили интерфейса
backend/
  app.py            # Flask, маршруты и проверка данных
  auth.py           # Регистрация, вход, выход, login_required
  messaging.py      # Blueprint чатов между студентами
  database.py       # PostgreSQL, схема и демоданные
scripts/build_static.py # Копирует стили в public/static для CDN Vercel
app.py              # Совместимый запуск: python app.py
pyproject.toml      # Зависимости Python и точка входа backend.app:app
uv.lock             # Зафиксированные версии для сборки Vercel
vercel.json         # Настройки Flask и сборки
requirements.txt
.env.example
```

Фронтенд и бэкенд разделены по папкам, но разворачиваются **одним проектом Vercel из корня репозитория**. HTML формируется сервером; отдельная Node.js-сборка и CORS не нужны. Существующие URL `/`, `/sales`, `/listing` и `/purchase` сохранены. `/api/health` проверяет подключение к базе и наличие таблицы `students`.

## Деплой на Vercel и облачная база Neon

1. Создайте проект PostgreSQL в [Neon](https://console.neon.tech/). В окне **Connect** скопируйте строку подключения с включённым **Connection pooling**. Она обычно содержит `-pooler` в имени хоста. Сохраните параметры SSL из выданной строки (`sslmode=require` и остальные, если они есть).
2. Для создания таблиц скопируйте `.env.example` в `.env` в корне проекта и замените `DATABASE_URL` на облачную строку. При желании задайте `DATABASE_URL_UNPOOLED` прямой строкой Neon: команда инициализации предпочитает её, приложение использует `DATABASE_URL`. Не публикуйте `.env` в Git и не передавайте пароль во фронтенд.
3. Выполните локально из корня:

   ```powershell
   python -m pip install -r requirements.txt
   python -m backend.app --init-db
   ```

   Команда создаёт четыре таблицы, пять учебных аккаунтов, четыре категории, 26 объявлений и пример покупки. Повторный запуск добавляет отсутствующие демотовары и обновляет имена учебных аккаунтов, сохраняя существующие покупки. Инициализация демоданных выполняется явно. Сборка Vercel не изменяет базу; миграции схемы выполняются отдельно перед публикацией. Используйте отдельную базу для этого учебного приложения.
4. Отправьте изменения репозитория в GitHub и импортируйте/откройте проект в Vercel. Настройки:

   | Поле | Значение |
   |---|---|
   | Root Directory | Корень репозитория (`.`), не `frontend` и не `backend` |
   | Framework Preset | Flask |
   | Build Command | Из `vercel.json`: `python scripts/build_static.py` |
   | Output Directory | Без пользовательского переопределения |
   | Install Command | По умолчанию, зависимости из `pyproject.toml` и `uv.lock` |
   | Python | 3.13, задан в `.python-version` |

5. В **Settings → Environment Variables** добавьте `DATABASE_URL` со строкой Neon для **Production**. Для **Preview** лучше использовать отдельную ветку/базу Neon, также предварительно инициализированную. `.env` с компьютера на Vercel не загружается.
6. Запустите **Redeploy** после сохранения переменных. Проверьте `/api/health`: ожидается `{"status":"ok","database":"ok"}`. Затем откройте каталог, создайте объявление, купите его от другого учебного аккаунта и проверьте `/sales`.

Стили при сборке копируются из `frontend/static` в `public/static`, откуда их раздаёт CDN Vercel. Генерируемая папка `public` не хранится в Git. Шаблоны из `frontend/templates` включаются в Python-функцию.

### Почему возникала ошибка PYTHON_ENTRYPOINT_NOT_FOUND

Раньше `app.py` запускал `ThreadingHTTPServer` только через `main()` и не экспортировал WSGI-приложение. Теперь `backend/app.py` экспортирует `app = Flask(...)`, а `pyproject.toml` явно указывает `backend.app:app`.

Не используйте предложенную в старом логе точку входа `apply_messaging:app`: там `app` — путь к файлу, а не веб-сервер. `apply_messaging.py` и `messaging.py` сохранены как старые необязательные материалы; они не подключены к Flask, исключены из Vercel и не должны запускаться для этой структуры. Мессенджер не был включён в исходном приложении.

Если сборка продолжает показывать старую ошибку, проверьте выбранную ветку/коммит, корневую папку и уберите старое переопределение точки входа. При ответе 503 проверьте `DATABASE_URL`, доступность базы и выполненную инициализацию. Создание Neon-проекта и фактический деплой требуют доступа к вашим аккаунтам и не выполняются самой конфигурацией.

Документация: [Python entrypoints](https://vercel.com/docs/functions/runtimes/python#python-entrypoints), [Flask на Vercel](https://vercel.com/docs/frameworks/backend/flask), [подключение Neon](https://neon.com/docs/connect/connect-from-any-app).

### Ошибка ModuleNotFoundError: No module named 'flask'

Vercel отдаёт приоритет `pyproject.toml` при установке Python-зависимостей. В нём должны быть объявлены Flask и psycopg2-binary в `[project].dependencies`; одного `requirements.txt` рядом недостаточно. `requirements.txt` сохраняется для локальной установки через pip, его список должен совпадать с `pyproject.toml`.

`uv.lock` фиксирует версии для Vercel. После изменения зависимостей обновите его командой `uv lock` и включите в коммит.

После изменения зависимостей отправьте новый коммит в GitHub и дождитесь деплоя именно этого коммита. При ручном Redeploy выберите новый деплой и отключите **Use existing Build Cache**. Повторный деплой старого коммита не применит исправления файлов.

## Локальный запуск

Требования: Python 3.13 и PostgreSQL 14+ (локальный, Docker или облачный).

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements.txt
# При использовании Docker вместо установленного PostgreSQL:
# docker compose up -d --wait db
python -m backend.app --init-db
python -m backend.app
```

Откройте http://127.0.0.1:8000. Сохранены команды `python app.py --init-db`, `python app.py` и `run_app.bat`. Для своего PostgreSQL измените `DATABASE_URL` в `.env`. Для базы со стандартными локальными значениями из примера выполните от администратора PostgreSQL:

```sql
CREATE ROLE marketplace WITH LOGIN PASSWORD 'marketplace';
CREATE DATABASE student_marketplace OWNER marketplace;
```

Запуск сервера сам по себе больше не создаёт таблицы. Выполните `--init-db` перед первым запуском. Переменные окружения имеют приоритет над `.env`. Для другого адреса/порта задайте `HOST` / `PORT`. Остановка сервера: Ctrl+C. `docker compose down` сохраняет данные в именованном томе.

## Проверки

```powershell
python -m unittest discover -s tests -v
python scripts/build_static.py
```

Для интеграционных проверок задайте `TEST_DATABASE_URL` тестовой PostgreSQL-базой. Тесты создают отдельную случайную схему, проверяют создание таблиц, каталог, фильтрацию, публикацию, покупку и одновременные покупки, затем удаляют только свою схему. Без этой переменной интеграционные тесты пропускаются.

Приложение остаётся учебной демонстрацией: аккаунт выбирается в форме без авторизации. Для использования реальными пользователями потребуется аутентификация и проверка прав на действия.

## Учебные материалы

`deliverables/Student_Marketplace_Task09.sql` — самостоятельный SQL-скрипт задания для пустой учебной базы. Для запуска сайта выполняйте `--init-db`; импортировать этот файл дополнительно не нужно.

## Team

| Student | ID | Project responsibility |
|---|---|---|
| Tynyshtyk Alis | `24B032081` | Systems analysis and requirements; main actions and tables |
| Medetkhan Aruzhan | `24B070509` | Application development; primary keys and data rules |
| Alkhan Yerdaulet | `24B031631` | Testing and integration; foreign keys and relationships |
| Tanirberdi Daulet | `24B032053` | Data and database; ERD and repeated data |
| Sembayev Zharas | `24B032016` | Architecture and security; SQL, decisions, and transactions |

## Loyalty & Rewards

See [Loyalty & Rewards System](docs/loyalty-rewards-system.md) for the local academic
demo, business rules, accounting, security, tests, and migration/rollback steps.
Demo rewards are disabled by default and are restricted to isolated local
`loyalty_*` databases. Production simulated checkout does not earn or spend points.
Database migrations are now an explicit release step; the static build does not
apply migrations automatically.

## User Profile & Seller Dashboard

See [profile implementation and local demo instructions](docs/user-profile-dashboard.md).
The dashboard reuses existing listings, purchases, reviews and rewards. Public
seller profiles expose a separate restricted projection. **Migration 012 must be
applied before deploying this version** because authenticated account queries use
its schema; coordinate any shared database upgrade separately before merging to
an automatically deployed branch. The local demo launcher never uses the shared
Neon database.

## Deployment and release checks

See [the deployment guide](docs/deployment.md) for the architecture, GitHub Actions,
Preview database setup, migration 012 rehearsal, smoke checks and recovery.
