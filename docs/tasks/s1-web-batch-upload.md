---
id: s1-web-batch-upload
owner: session-1
scope:
  - apps/web/src/routes/QueueScreen.tsx
  - apps/web/src/components/UploadCard.tsx
  - apps/web/src/components/AppLayout.tsx
  - apps/web/src/lib/upload.ts
  - apps/web/src/lib/upload.test.ts
  - apps/web/e2e/batch-upload.spec.ts
  - apps/web/src/api/client.ts
  - docs/tasks/s1-web-batch-upload.md
depends_on: [s1-web-test-harness]
status: done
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
- **Тегов нет до появления `PATCH /documents`.** `Document.attrs` уже есть в контракте, но
  загрузка не принимает теги, а поле, которое молча выбрасывается, хуже отсутствующего. Имя файла
  редактируется по-настоящему: оно уходит в `title` и переживает перезапуск.
- **Индикатор в шапке читает тот же `/jobs`**, что и экран очереди: один источник правды.

## DoD

| DoD | Где |
|---|---|
| `multi-file-queue` | `UploadCard.tsx`: `multiple`, drag-and-drop, удаление из очереди; правила в `lib/upload.ts` |
| `per-file-title` | название редактируется на каждый файл; ошибка одного файла не отменяет остальные |
| `clipboard-paste` | `Cmd/Ctrl+V` со скриншотом добавляет файл в очередь |
| `global-badge` | `AppLayout.tsx`: «Обработка 3/10» из `/jobs`, виден с любого экрана |
| `e2e-two-files` | `apps/web/e2e/batch-upload.spec.ts`: два файла → две отправки и видимая очередь |
