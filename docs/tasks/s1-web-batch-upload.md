---
id: s1-web-batch-upload
owner: session-1
scope:
  - apps/web/src/routes/QueueScreen.tsx
  - apps/web/src/components/UploadCard.tsx
  - apps/web/src/components/AppLayout.tsx
  - apps/web/src/lib/upload.ts
  - apps/web/src/lib/upload.test.ts
  - apps/web/src/api/client.ts
  - docs/tasks/s1-web-batch-upload.md
depends_on: [s1-web-test-harness]
status: planned
dod:
  - multi-file-queue
  - per-file-title
  - clipboard-paste
  - global-badge
  - e2e-two-files
---

# s1-web-batch-upload: пачка файлов и видимые задачи

## Зачем

`UploadCard` (`apps/web/src/routes/QueueScreen.tsx:559`) принимает один файл, а после отправки
пользователь уходит на экран очереди, чтобы узнать, что происходит. Сканы приходят пачками с
телефона, и загружать их по одному - работа, которую делает интерфейс.

## Границы

- Входит: drag-and-drop нескольких файлов, вставка из буфера, название и теги на каждый файл до
  старта, глобальный индикатор активных задач в шапке.
- Не входит: клиентский SHA-256, параллельная отправка, возобновляемая загрузка, теги как
  фильтр (фаза 4).

## Решения

- **Файлы уходят последовательно.** Очередь заданий и так обрабатывает по одному; параллельные
  `POST /documents` только увеличивают шанс упереться в лимит и не ускоряют OCR.
- **Дубликаты определяет сервер.** `stage_upload` уже адресует блоб по содержимому, а ingest
  проверяет `document_by_hash`; клиентский хеш дал бы бейдж «уже в индексе» ценой чтения всего
  файла в браузере - не делаем.
- **Теги пишутся в `attrs` при загрузке.** `Document.attrs` уже есть в контракте, но
  `PATCH /documents` появится в фазе 4; до этого тег остаётся черновиком в очереди, а не лживым
  обещанием.
- **Индикатор в шапке читает тот же `/jobs`**, что и экран очереди: один источник правды.

## DoD

| DoD | Где |
|---|---|
| `multi-file-queue` | `UploadCard.tsx`: `multiple`, drag-and-drop, удаление из очереди |
| `per-file-title` | имя и теги редактируются до отправки, ошибка файла не отменяет пачку |
| `clipboard-paste` | `Cmd/Ctrl+V` со скриншотом добавляет файл первым в очередь |
| `global-badge` | `AppLayout.tsx`: `OCR 3/10` из `/jobs`, виден с любого экрана |
| `e2e-two-files` | Playwright: две загрузки → два задания в очереди |
