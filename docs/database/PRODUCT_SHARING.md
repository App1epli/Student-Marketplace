# Обмен ссылками на товары (Product Sharing)

**Автор:** Daulet Tanirberdi (`daulet-tn`)  
**Роль в проекте:** Database Management & Business Logic

---

## 1. Назначение функционала

Документ описывает механизм **Product Sharing** — возможность быстро поделиться прямой ссылкой на страницу конкретного товара (`/items/<product_id>`) через системное меню «Поделиться» (`Web Share API`) или копирование в буфер обмена.

## 2. Какую проблему решает

Студенты часто обсуждают покупки в мессенджерах (Telegram, WhatsApp) или пересылают объявления одногруппникам. Без кнопки «Поделиться» пользователю приходилось вручную выделять URL из адресной строки браузера, что особенно неудобно на мобильных устройствах.

## 3. Как работала система до изменений

- На карточке товара (`/items/<product_id>`) не было кнопки для быстрого копирования или отправки ссылки.
- Обратная связь пользователю о скопированной ссылке отсутствовала.

## 4. Что было добавлено или улучшено

В рамках PR #5 (`38b2a66`, автор **Daulet Tanirberdi**) и последующего рефакторинга фронтенда:

- На страницу товара (`frontend/templates/item.html`) добавлена кнопка `#share-listing` и область статуса `#share-feedback`.
- В `frontend/static/item.js` реализована прогрессивная логика:
  1. На мобильных и поддерживаемых браузерах вызывается нативный `navigator.share(...)`.
  2. На десктопе используется `navigator.clipboard.writeText(url)` с выводом локализованного сообщения `Link copied!`.
  3. Если оба API недоступны (например, старый браузер или небезопасный контекст), ссылка выводится текстом `Copy this link: {url}`.

## 5. Какие файлы отвечают за реализацию

| Файл | Назначение |
|---|---|
| `frontend/templates/item.html` | Кнопка `id="share-listing"` с `data-title` и элемент `id="share-feedback"` |
| `frontend/static/item.js` | Клиентский скрипт обработки нажатия, `navigator.share` / `navigator.clipboard` |
| `backend/app.py` | Маршрут `GET /items/<int:product_id>` (`item_detail()`), обслуживающий постоянную ссылку на товар |
| `backend/locales/ru.json`, `kk.json` | Переводы сообщений обратной связи на русский и казахский языки |

## 6. Подробное объяснение принципа работы

```mermaid
flowchart TD
    A["Нажатие кнопки Share (#share-listing)"] --> B["Формирование URL: location.origin + location.pathname"]
    B --> C{"Поддерживается navigator.share?"}
    C -- "Да" --> D["Открытие системного диалога Share"]
    C -- "Нет" --> E{"Поддерживается navigator.clipboard?"}
    E -- "Да" --> F["Копирование в буфер + вывод 'Link copied!'"]
    E -- "Нет" --> G["Вывод текста 'Copy this link: ...'"]
```

- Ссылка формируется как `location.origin + location.pathname` (например, `https://.../items/12`), без лишних временных query-параметров.
- Отмена системного диалога пользователем (`AbortError`) перехватывается тихо, без показа ошибки.

## 7. Примеры реального кода проекта с объяснениями

Полный код клиентского обработчика из `frontend/static/item.js`:

```javascript
(() => {
  const button = document.getElementById('share-listing');
  const feedback = document.getElementById('share-feedback');
  if (!button || !feedback) return;
  const t = window.marketplaceTranslate;
  button.addEventListener('click', async () => {
    const url = location.origin + location.pathname;
    try {
      if (navigator.share) {
        await navigator.share({title: button.dataset.title, text: t('Check out this item on Student Marketplace!'), url});
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url);
        feedback.textContent = t('Link copied!');
      } else {
        feedback.textContent = t('Copy this link: {url}', {url});
      }
    } catch (error) {
      if (error.name !== 'AbortError') feedback.textContent = t('Could not share this link.');
    }
  });
})();
```

## 8. Взаимодействие с базой данных

- Сам механизм копирования/шаринга работает полностью на стороне клиента и не создаёт лишних запросов в PostgreSQL.
- При переходе по полученной ссылке срабатывает маршрут `GET /items/<int:product_id>` (`item_detail()` в `backend/app.py`), который загружает данные товара, фотографии, рейтинги и продавца из PostgreSQL.

## 9. Примеры использования

1. Открыть любой товар в каталоге (`/items/1`).
2. Нажать кнопку **Share** («Поделиться»).
3. На компьютере ссылка автоматически скопируется в буфер обмена, а под кнопкой появится уведомление **«Ссылка скопирована!»** (`Link copied!`).

## 10. Инструкция по проверке работоспособности

1. Запустите локальный сервер (`python app.py`) и откройте страницу любого товара `/items/1`.
2. Нажмите кнопку «Поделиться» и вставьте содержимое буфера обмена в адресную строку новой вкладки — должна открыться та же страница товара.
3. Проверьте доступность маршрута через тест:
   ```bash
   .venv/bin/python -m unittest tests.test_app.ApplicationTests.test_checkout_id_bounds_and_money -v
   ```

## 11. Известные ограничения

- `navigator.clipboard.writeText()` в браузерах работает только в безопасном контексте (`https://` или `http://localhost` / `http://127.0.0.1`). При открытии сайта по локальному IP без HTTPS срабатывает резервная ветка с текстовым выводом ссылки.
- Счётчик числа переходов или поделившихся пользователей в базе данных не ведётся.

## 12. Возможные вопросы преподавателя и ответы на них

- **Вопрос:** *Зачем в коде три ветки (`navigator.share`, `navigator.clipboard`, текстовый фолбэк)?*  
  **Ответ:** Это принцип прогрессивного улучшения (progressive enhancement): на мобильных устройствах открывается удобное системное меню, на десктопе ссылка копируется в один клик, а при отсутствии прав на буфер обмена пользователь всё равно получает готовую ссылку.
- **Вопрос:** *Почему в URL не включаются параметры поиска или фильтры?*  
  **Ответ:** Получатель ссылки хочет открыть конкретный товар по постоянному адресу `/items/<id>`, а не чужие фильтры каталога.
