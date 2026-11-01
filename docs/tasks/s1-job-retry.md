---
id: s1-job-retry
owner: session-1
scope:
  - apps/api/src/ocrrag_api/jobs.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/test_api.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/lib/format.ts
  - apps/web/src/lib/format.test.ts
  - apps/web/src/routes/QueueScreen.tsx
  - apps/web/e2e/retry.spec.ts
  - tests/e2e/test_api_skeleton.py
  - docs/adr/0037-job-retry.md
  - docs/tasks/s1-job-retry.md
depends_on: [s1-web-design]
status: done
dod:
  - unit-ledger
  - auto-resume-skips-done
  - retry-new-job
  - partial-state
  - retry-endpoint
  - web-retry-card
  - journal-v2-migration
  - backend-web-e2e-tests
---

# s1-job-retry: повтор только незавершённой работы

## Зачем

Упавшее задание было тупиком: `failed` терминален, автоматическое возобновление
начинало пакет с первого файла, а `processed` не говорил, какие документы уже в
индексе. Один повреждённый скан ронял весь пакет, хотя остальные файлы были готовы.

## Границы

- Входит: журнал единиц работы, продолжение после ошибки одного файла, состояние
  `partial`, новый job для повтора с `retry_of`, `POST /jobs/{id}/retry`, карточка
  повтора и список ошибок в веб-интерфейсе, миграция журнала v1.
- Не входит: чекпоинты внутри одного документа, внешняя очередь, параллельные
  воркеры, автоматический повтор по расписанию, удаление старых job.

## Решения

- **Единица восстановления - документ.** `JobUnit` хранит ключ, имя, состояние,
  попытки, ошибку и id документа. OCR по страницам не чекпоинтится: запись документа
  атомарна, а повторный ingest идемпотентен.
- **Снимок делается один раз.** Загрузка, раскрытые пути, названные источники или
  найденный корпус фиксируются в журнале до первого документа. Повтор читает тот же
  снимок и не подхватывает файлы, появившиеся позже.
- **Ошибка файла не ошибка задания.** `PermanentError` помечает единицу `failed` и
  работа продолжается. `TransientError`, `ConfigError`, `DeadlineExceeded` и
  внутренние сбои останавливают job: следующие файлы упадут по той же причине.
- **Три исхода.** `done` - готовы все, `partial` - готовы не все, `failed` - не готов
  ни один. `processed` считается по журналу единиц, а не отдельным счётчиком.
- **Повтор - новый job.** Родитель остаётся `failed`/`partial` как история. Ребёнок
  получает `retry_of` и только `failed` + `pending` единицы. Активный повтор - `409`,
  завершённый родитель - `409`, отменённый - не повторяется.
- **Журнал v2.** Старые записи читаются и мигрируют в единицы: успешный префикс по
  `processed`, остальное - незавершённая работа. Файл перезаписывается в v2 только
  при следующем изменении состояния.

## DoD

| DoD | Где |
|---|---|
| `unit-ledger` | `jobs.py`: `JobUnit`, `UnitState`, `_prepare`, `_refresh_progress` |
| `auto-resume-skips-done` | `_resume` сбрасывает только `running`; `_ingest` пропускает `done` и `failed` |
| `retry-new-job` | `JobRegistry.retry`: `retry_of`, только `failed` + `pending`, `JobRetryActive` |
| `partial-state` | `JobState.partial`, `_outcome`, `JobFailure` в API |
| `retry-endpoint` | `POST /jobs/{job_id}/retry` → `202 JobStatus`, конфликты → `409 JobConflict` |
| `web-retry-card` | `QueueScreen.tsx`: ошибки по файлам, «Повторить», переход на ребёнка |
| `journal-v2-migration` | `JOURNAL_VERSION = 2`, `_legacy_units`, тест возобновления v1 |
| `backend-web-e2e-tests` | `apps/api/tests/test_api.py`, `apps/web/e2e/retry.spec.ts`; `tests/e2e/test_api_skeleton.py` изолирует `jobs_root`, чтобы прогон был повторяемым |
