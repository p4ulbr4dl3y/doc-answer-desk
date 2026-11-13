---
id: web-ru-refusals
owner: arena
scope:
  - apps/web/src/lib/errors.ts
  - apps/web/src/lib/errors.test.ts
  - apps/web/src/components/PageEditor.test.tsx
  - apps/web/nginx.conf
  - apps/web/public/50x.html
  - apps/web/public/busy.html
  - apps/web/public/error.css
  - tests/test_edge_error_pages.py
  - docs/multi-node.md
  - docs/tasks/web-ru-refusals.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: []
status: review
dod:
  - every-wire-refusal-has-its-own-russian-sentence
  - a-refused-field-is-named-without-printing-server-text
  - edge-refusals-read-as-russian-for-navigation-and-xhr
  - tests-and-docs-updated
  - make-check-green
---

# web-ru-refusals: отказы, которые читатель получает по-русски

## Зачем

Копия экранов русская, а два места на том же экране говорили не с читателем. Первое —
отказы, у которых не было своего предложения: администратор, создающий второй ключ с тем же
именем, читал «Действие уже неактуально — обновите страницу» (это 409, а 409 бывает разный),
а `LayoutInvalid`, `KeyInvalid`, `JobQueueFull` и `RateLimited` не говорили ничего сверх
«Не удалось выполнить действие». Второе — отказы самого края: страницы nginx `502 Bad Gateway`
и `429 Too Many Requests` были единственным английским текстом, который пользователь видел
гарантированно, и увидеть их можно было именно тогда, когда приложение уже не отвечает.

## Объём

- `lib/errors.ts`: словарь кодов расширен до всей опубликованной лексики адаптера
  (`KeyConflict`, `KeyInvalid`, `LayoutConflict`, `LayoutInvalid`, `JobQueueFull`,
  `RateLimited`, `ConfigError`, `DeadlineExceeded`, `PermanentError`, `Conflict`,
  `ServiceUnavailable`, `PayloadTooLarge`, `UnsupportedMediaType`, `MethodNotAllowed`),
  ветка по статусу дополнена 429.
- Отказ формы называет поле: путь провода (`body.name`, `body.page.blocks.0.text`)
  переводится в слово («Имя», «Страница»), английское сообщение сервера не печатается
  никогда. Путь, для которого слова нет, оставляет общее предложение — догадка о чужом
  словаре хуже, чем «проверьте введённые данные».
- Край: `public/50x.html` (502/503/504) и `public/busy.html` (429) на бумаге продукта со
  своим `error.css` (CSP края разрешает только `style-src 'self'`), `error_page` в
  `nginx.conf` и конверт `{"error": {code, message}}` в `location @edge_busy` / `@edge_down`
  для вызовов, которые не являются навигацией. Ответы upstream не перехватываются, поэтому
  5xx от API сохраняют свои коды и текст.

## Чего здесь нет

- Сырые строки исключений плагина в очереди (`JobRow`, `JobFiles`) остаются: это диагностика
  под русским предложением, и без неё поддержка теряет единственный след. Ключи тегов и
  права ключей без слова остаются токенами — по ADR-0085 словарь не выдумывает имён.
- CLI и `/docs` остаются английскими: это инструменты инженера, а не экран читателя.

## Проверка

- `npm test` — словарь и имена полей (`src/lib/errors.test.ts`), поведение редактора
  страницы (`PageEditor.test.tsx`).
- `pytest tests/test_edge_error_pages.py` — соответствие `error_page` → файл, язык страниц и
  конверта, отсутствие `add_header` в JSON-блоках (иначе они перестали бы наследовать
  заголовки сервера).
- `make check`, `make ui-check`.
