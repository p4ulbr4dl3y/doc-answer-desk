---
id: s3-state-jobs-to-services
owner: arena
scope:
  - services/src/ocrrag_services/jobs/__init__.py
  - services/src/ocrrag_services/jobs/backend.py
  - services/src/ocrrag_services/jobs/cluster.py
  - services/src/ocrrag_services/jobs/journal.py
  - services/src/ocrrag_services/jobs/journal_delta.py
  - services/src/ocrrag_services/jobs/model.py
  - services/src/ocrrag_services/jobs/pg.py
  - services/src/ocrrag_services/jobs/pg_schema.py
  - services/src/ocrrag_services/jobs/registry.py
  - services/src/ocrrag_services/jobs/store.py
  - services/tests/jobs_conformance.py
  - services/tests/test_jobs_backend.py
  - services/tests/test_jobs_journal.py
  - services/tests/test_jobs_pg.py
  - services/tests/test_jobs_recovery.py
  - services/tests/test_jobs_stream.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/routes/jobs.py
  - apps/api/src/ocrrag_api/routes/errors.py
  - apps/api/src/ocrrag_api/routes/health.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/test_api.py
  - apps/api/tests/test_contract.py
  - docs/tasks/s3-state-jobs-to-services.md
  - docs/tasks/README.md
depends_on: [s2-state-lib-pgstate]
status: done
dod:
  - move-only-no-logic-change
  - api-imports-facade-only
  - openapi-unchanged
  - conformance-both-backends
  - size-budget
  - docs-index-fresh
---

# s3-state-jobs-to-services: задания `apps/api` → `services` (move-only)

## Зачем

Журнал заданий (~2.2k строк) жил в HTTP-адаптере: приём задания, lease, fencing, sweep,
адмиссия под advisory lock. Это durability слоя служб (ADR-0073 §3/§4), не HTTP.

## Границы

- Входит: `git mv` десяти модулей в `services/src/ocrrag_services/jobs/`
  (`model`/`journal`/`journal_delta`/`store`/`pg`/`pg_schema`/`cluster`/`registry`/
  `backend` + фасад `__init__.py` с `__all__`); `jobs_conformance.py` и пять
  `test_jobs_*` — в `services/tests/`; `DEFAULT_JOBS_ROOT` переезжает в `jobs/store.py`;
  импорты приложения перенаправлены на фасад `ocrrag_services.jobs`.
- Не входит: любая логическая правка (JOURNAL_VERSION=2, семантика lease/fencing,
  ретраи, лимиты — байт-в-байт); OpenAPI (модели `Job*` в `schemas.py` — те же имена);
  keys (s4).

## Решения по ходу

- `data_paths.py` удалён: `DEFAULT_JOBS_ROOT` живёт в `jobs/store.py` (потребитель —
  `FileLedger`), ключи — в `keys/paths.py` (s4); цикл backend↔registry не возник.
- `services/tests/jobs_conformance.py` — общий хелпер обоих бэкендов (file, pg): общий
  контракт «последний-админ»-подобных инвариантов jobs — admission, claim, retry.
- Мёртвое на проде (`job_journal.py`/PERF-04 delta) переехало как есть; его выключить или
  оживить — отдельное решение, не в этой фазе.
- `apps/api/tests/test_api.py` теперь импортирует фасад; `test_contract.py` — только
  `ocrrag_services.jobs.registry` для сверки таблицы; глубиной ниже фасада код не ходит
  (новое правило `ARCH037`, см. s5).
- Известный остаток: `test_jobs_recovery.py::test_an_append_only_log_replays_into_the_snapshot`
  ждёт `registry._read_all()` и `<id>.jsonl`-дельты; на чистом HEAD `c344dbc` тест
  тоже падает (воспроизведено на копии HEAD) — дельта-журнал PERF-04 недописан, к
  переезду отношения не имеет. Не чинил в рамках move; вопрос — владельцу tests/apps.

## Проверено (2026-11-08)

- Копия репозитория с `requires-python = ">=3.11"`: полный непомеченный прогон —
  **21 failed / 2015 passed**, множество падений совпадает с чистым HEAD один в один (с учётом
  переименования путей `test_jobs_recovery`/`test_dsn_policy` после переезда). Новых —
  ноль.
- `python3 -m compileall` на дереве: чисто (кроме двух известных 3.12-only файлов —
  `core/tracing.py`, `services/keys/audit.py`, они остаются на 3.12 в репозитории).
- OpenAPI/`schema.d.ts` не трогались: ни одна публичная модель не переименована.
- `make test-integration` в песочнице не перезапускался (нет CPython 3.12 и Postgres-контейнера);
  pg-conformance jobs под маркером `postgres` подхватится job `integration` в CI.
