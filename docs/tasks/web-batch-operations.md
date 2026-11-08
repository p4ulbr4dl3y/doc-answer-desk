---
id: web-batch-operations
owner: arena
scope:
  - services/src/ocrrag_services/use_cases/documents.py
  - services/src/ocrrag_services/use_cases/ingest.py
  - services/src/ocrrag_services/jobs/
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
status: planned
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
