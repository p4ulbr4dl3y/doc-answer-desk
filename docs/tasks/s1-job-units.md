---
id: s1-job-units
owner: arena
scope:
  - docs/tasks/s1-job-units.md
  - docs/adr/0092-one-file-of-a-job.md
  - docs/adr/0037-job-retry.md
  - docs/ADR_INDEX.md
  - docs/OPEN_TASKS.md
  - docs/tasks/README.md
  - docs/API.md
  - docs/design/journal.md
  - scripts/size_baseline.json
  - scripts/web_size_baseline.json
  - services/src/ocrrag_services/jobs/__init__.py
  - services/src/ocrrag_services/jobs/model.py
  - services/src/ocrrag_services/jobs/journal.py
  - services/src/ocrrag_services/jobs/job_units.py
  - services/src/ocrrag_services/jobs/registry.py
  - services/src/ocrrag_services/jobs/worker.py
  - services/src/ocrrag_services/jobs/unit_ops.py
  - services/src/ocrrag_services/jobs/store.py
  - services/src/ocrrag_services/jobs/pg.py
  - services/src/ocrrag_services/jobs/cluster.py
  - services/tests/test_job_units.py
  - services/tests/test_jobs_pg.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/wiring.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/job_schemas.py
  - apps/api/src/ocrrag_api/routes/jobs.py
  - apps/api/src/ocrrag_api/routes/job_units.py
  - apps/api/tests/test_job_unit_routes.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/jobUnits.ts
  - apps/web/src/lib/jobUnits.ts
  - apps/web/src/lib/jobUnits.test.ts
  - apps/web/src/lib/jobs.ts
  - apps/web/src/components/JobFiles.tsx
  - apps/web/src/components/JobFiles.test.tsx
  - apps/web/src/components/JobRow.tsx
  - apps/web/src/components/JobList.tsx
  - apps/web/src/routes/QueueScreen.tsx
  - apps/web/src/routes/QueueScreen.test.tsx
  - apps/web/src/routes/queue/useJobFiles.ts
  - apps/web/src/routes/queue/useJobFiles.test.tsx
depends_on: [s1-heading-offer]
status: review
dod:
  - waiting-file-is-taken-back-and-renamed
  - file-in-flight-is-skipped
  - cancelled-job-resumes-with-its-names
  - one-failed-file-is-retried-alone
  - every-file-shows-its-state-and-reason
  - requests-survive-another-node
  - checks-green
---

# s1-job-units: один файл задания

## Цель
После «Загрузить» любую ошибку можно исправить, не начиная заново: действие относится к
одному файлу задания, а не к заданию целиком (ADR-0092).

## Что сделано
- Сервисы: состояние единицы `skipped`; `skip_unit`, `rename_unit`, `retry(unit=…)`;
  повтор отменённого задания; своя область отмены у читаемого файла; единицы
  планируются при приёме; запросы `skip_requested`/`title_requested` в журнале v4;
  в Postgres — условные запросы и fenced-запись, которая их не стирает; исполнитель
  читает запросы перед каждым файлом и на heartbeat. Исполнение задания вынесено из
  `registry` в `worker`.
- API: `DELETE`/`PATCH /v1/jobs/{id}/units/{index}`, `POST …/retry`; `JobStatus.units[]`;
  модели задания вынесены в `job_schemas`.
- Веб: список файлов в карточке задания с состоянием, причиной ошибки и действием;
  «Продолжить» у отменённого задания.

## Вне scope
- Порядок и приоритет в очереди, пауза.
- Удаление прочитанного документа из карточки — остаётся в описи.
- Повтор одного файла, пока задание идёт.
- E2E-сценарии Playwright: в этой среде браузеров нет, покрыто unit-тестами.

## Как проверить
- `uv run pytest -q services/tests/test_job_units.py apps/api/tests/test_job_unit_routes.py`
- `OCRAG_JOBS_PG_DSN=… uv run pytest -q services/tests/test_jobs_pg.py` — три теста про
  единицы, включая «запрос пришёл на другой узел».
- `cd apps/web && npx vitest run src/components/JobFiles.test.tsx src/lib/jobUnits.test.ts
  src/routes/queue`
