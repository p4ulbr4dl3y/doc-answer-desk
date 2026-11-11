---
id: s1-one-way-in
owner: arena
scope:
  - docs/tasks/s1-one-way-in.md
  - docs/adr/0090-one-way-in.md
  - docs/API.md
  - docs/DESIGN.md
  - docs/design/journal.md
  - docs/ADR_INDEX.md
  - docs/OPEN_TASKS.md
  - docs/tasks/README.md
  - scripts/size_baseline.json
  - scripts/web_size_baseline.json
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/routes/jobs.py
  - apps/api/tests/test_api.py
  - services/src/ocrrag_services/service.py
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/use_cases/ingest.py
  - services/src/ocrrag_services/jobs/model.py
  - services/src/ocrrag_services/jobs/job_units.py
  - services/src/ocrrag_services/jobs/registry.py
  - services/src/ocrrag_services/jobs/journal.py
  - services/tests/test_service.py
  - services/tests/test_jobs_recovery.py
  - services/tests/test_jobs_pg.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/client.ts
  - apps/web/src/api/batch.ts
  - apps/web/src/api/queries/jobs.ts
  - apps/web/src/lib/upload.ts
  - apps/web/src/lib/upload.test.ts
  - apps/web/src/hooks/uploads.ts
  - apps/web/src/components/Uploads.tsx
  - apps/web/src/components/SourceLine.tsx
  - apps/web/src/components/SourcePicker.tsx
  - apps/web/src/components/SourcePicker.test.tsx
  - apps/web/src/routes/QueueScreen.tsx
  - apps/web/src/routes/QueueScreen.test.tsx
depends_on: [web-source-twins]
status: review
dod:
  - picked-sources-wait-as-drafts
  - typed-title-reaches-the-document
  - title-survives-restart-and-retry
  - checks-green
---

# s1-one-way-in: файл из папки добавляется тем же путём, что файл с компьютера

## Цель
Выбранные в списке папки файлы не запускают задание сразу, а ложатся в «Файлы к
загрузке» рядом с файлами с компьютера: их можно назвать, убрать и отправить одной
кнопкой (ADR-0090).

## Что сделано
- API: `IngestRequest.titles` — объект `адрес → название`; `POST /v1/ingest` передаёт его
  в задание.
- Сервисы: `checked_titles` (отказ до долговечности), `Job.source_titles` в модели,
  журнале и задании-повторе; `ingest_source(..., title=)` — набранное имя побеждает
  сохранённое.
- Веб: черновик двух видов (`file` | `source`) в `lib/upload.ts`; `useUploads` отправляет
  загрузку и/или ingest и оставляет строки отклонённой половины; `DraftList` печатает
  «из папки» вместо размера и адрес у близнецов; `SourcePicker` кладёт в список («К
  загрузке (N)»); `SourceLine` не предлагает то, что уже в списке, а для одного файла
  даёт «Назвать…».

## Вне scope
- «Добавить все» остаётся мгновенным, без черновиков.
- Один запрос и одно задание на смешанный список.
- Загрузка файла по-прежнему молча игнорирует негодное название; `ingest` — отказывает.
- Playwright-сценарий на новый путь: в песочнице нет браузера, покрыто vitest-тестами
  экрана.

## DoD
`make check BASE=main`; в `apps/web` — `format`, `lint`, `typecheck`, `test`, `build`;
`make design web-size web-boundary docs-check`.
