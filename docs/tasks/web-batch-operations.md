---
id: web-batch-operations
owner: arena
scope:
  - services/src/ocrrag_services/use_cases/documents.py
  - services/src/ocrrag_services/use_cases/ingest.py
  - services/src/ocrrag_services/jobs/
  - apps/api/src/ocrrag_api/batch_schemas.py
  - apps/web/src/api/batch.ts
  - apps/web/src/lib/wire.ts
  - apps/web/e2e/fixtures/corpus-list.ts
  - docs/SECURITY.md
  - docs/tasks/README.md
  - services/src/ocrrag_services/views.py
  - services/tests/
  - apps/api/src/ocrrag_api/routes/documents.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/client.ts
  - apps/web/src/api/types.ts
  - apps/web/src/api/queries/documents.ts
  - apps/web/src/api/queries/jobs.ts
  - apps/web/src/routes/CorpusScreen.tsx
  - apps/web/src/routes/corpus/SelectionBar.tsx
  - apps/web/src/hooks/uploads.ts
  - apps/web/src/components/Uploads.tsx
  - apps/web/e2e/batch-upload.spec.ts
  - apps/web/e2e/corpus-facets.spec.ts
  - docs/tasks/web-batch-operations.md
depends_on: [web-wire-bounds]
status: done
dod:
  - one-request-per-batch
  - batch-is-a-job
  - partial-failure-is-reported
  - web-deletes-its-loops
  - ui-check
  - e2e-batch
---

# web-batch-operations: пакет — одно задание, а не N запросов

## Зачем

Три места, где браузер изображает пакетную операцию циклом:

| Место | Что делает | Чем плохо |
|---|---|---|
| `routes/CorpusScreen.tsx:~228` `assignTag` | `for (… of selectedIds) await PATCH /documents/{id}` | 200 документов = 200 запросов; сбой на 137-м оставляет 136 тегов и сообщение «Тег не назначился»; «прогресс» — счётчик на клиенте |
| `routes/CorpusScreen.tsx:~250` `deleteSelected` | `for (… of selectedIds) await DELETE` | то же; удаление вдобавок необратимо, а «Не всё удалилось» не говорит, что именно |
| `hooks/uploads.ts:65` | `for (… of drafts) await POST /documents` | загрузка пачки — N последовательных multipart-запросов; OCR-очередь получает N независимых заданий вместо одного, и в списке очереди они не связаны |

У сервера уже есть ровно тот механизм, который нужен: durable jobs с журналом, стадиями,
прогрессом, отменой и повторами (`services/jobs`, `POST /v1/jobs`, SSE `/v1/jobs/stream`).
Клиентский цикл — это самодельная, неатомарная и неповторяемая версия того же.

## Границы

- Входит: `POST /v1/documents/batch` с `action: tag|untag|delete`, `document_ids[]` (≤
  `MAX_FILTER_DOCUMENTS`); задание, которое пишет журнал по элементам; `POST /v1/documents/batch-upload`
  либо `POST /v1/jobs` с массивом upload-ids, чтобы пачка файлов стала одной задачей.
- Не входит: транзакционность изменений в store (она есть на уровне одной строки), новые scopes
  (используется `ingest`), изменения `Store`-порта.

## Решение по семантике (зафиксировать в докстринге роута)

Пакет **best-effort и отчётный**, не транзакционный: 200 документов не должны откатываться
из-за одного. Ответ — `{job_id, state}`, а итог виден в задании: `failures[{target, error}]`
уже есть в `JobStatus` (`apps/api/schemas.py:181`), и `JobList` его рисует. Клиенту остаётся
не изобретать прогресс, а показать задание.

## Шаги

1. `use_cases/documents.py`: `apply_batch(principal, action, ids, attrs)`; проверка scope один
   раз, курсор по `ids`, отчёт по каждому; повторный тег — идемпотентен.
2. `services/jobs`: тип задания `batch`; прогресс по числу обработанных id; отмена между
   элементами (как у ingest).
3. `apps/api/routes/documents.py`: `POST /v1/documents/batch` (202), схема `BatchRequest`,
   ошибки из `DOCUMENT_ERRORS`; `MAX_FILTER_DOCUMENTS` как предел тела.
4. `apps/api/routes/documents.py`: `POST /v1/documents/uploads` с массивом файлов → одно задание
   на пачку (multipart, каждый файл сохраняется до ответа, как одиночный, ADR-0033).
5. Веб: `assignTag`/`deleteSelected` шлют один запрос и открывают задание в очереди;
   `hooks/uploads.ts` отправляет пачку одним запросом, `useUploads.submit` теряет цикл и
   счётчик `sent`.
6. `SelectionBar`: «удалить 137 документов» → одна кнопка, одно подтверждение, одно задание.

## DoD

- Тег на 200 документов: 1 HTTP-запрос, 1 задание в `/v1/jobs`, e2e проверяет счётчик запросов.
- Сбой на середине (фейковый store, падающий на 3-м документе): задание завершается `partial`,
  `failures` содержит ровно один элемент, остальные применены.
- `grep -rn "for (const .* of .*) *{" apps/web/src/routes/CorpusScreen.tsx` — циклов с `await api.` нет.
- `make ui-check`, `make ui-e2e`, `make check` зелёные.

## Результат

- `POST /v1/documents/batch`: одна задача на tag, untag или delete; максимум 200 разных
  id, проверка `ingest` до постановки. Результат не транзакционный: журнал пишет каждый
  элемент, ошибки не останавливают остальные, повтор выбирает неуспешные элементы.
- `POST /v1/documents/uploads`: один multipart, одно задание, пофайловый журнал; байты
  сохраняются до 202. Ограничены и количество файлов (200), и общий размер запроса
  (существующий `MAX_BODY_BYTES`); веб предупреждает при сумме файлов более 64 МиБ.
  При отказе после сохранения первого файла незанятый blob может остаться, как и при
  отказе очереди после одиночного staging; задания при этом нет.
- Отмена пакетного изменения учитывается между элементами. При повторе удаления после
  сбоя до записи успеха 404 не объявляется успехом: в ошибке указана неоднозначность.
- Журнал v3 хранит намерение новых заданий; v1 и v2 читаются. Старые worker-реплики не
  должны работать одновременно с новыми: они отвергнут v3 и могут задержать очередь.
  Обновить все реплики перед приёмом новых заданий; откат на старую версию без миграции
  журнала не поддерживается. Эта версия не даёт старому worker принять batch за corpus.
- UI отправляет один запрос и открывает задачу; значения прогресса и ошибок — из журнала.
  Размеры затронутых файлов не добавили новых нарушений size-гейтов.

## Проверки и ограничения

- TypeScript, ESLint, Vite build и Vitest: **707 passed**.
- Целевые Playwright-сценарии: **8 passed**, включая 200 документов/один запрос и два
  файла/один запрос. Полный e2e: **34 passed, 8 failed**; те же восемь падают на
  исходном `680fa43` при проверке тех же файлов. Chromium взят из npm и запускался с
  библиотеками из его пакета, не из штатного дистрибутива Playwright.
- На временной копии с адаптацией синтаксиса под Python 3.11: 13 новых целевых тестов
  прошли; набор API/auth/jobs: **185 passed, 2 failed**, оба падения есть в baseline.
  Полный прогон копии не эквивалентен штатному: нет Python 3.12 и установленных workspace
  plugins; он показал ошибки окружения и исходные падения. PostgreSQL-кластер не проверен.
- `make check` и `make ui-check` не зелёные в этом окружении: штатный Python 3.12/uv
  недоступен; ранее существовавшие нарушения size и дубли ADR остались. Проверен
  `export_wire_vocab.py --check`; новые превышения size отсутствуют.
