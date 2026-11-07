---
id: b4-jobs-pg
owner: arena
scope:
  - apps/api/src/ocrrag_api/jobs_store.py
  - apps/api/src/ocrrag_api/jobs_pg.py
  - apps/api/src/ocrrag_api/jobs_pg_schema.py
  - apps/api/src/ocrrag_api/jobs_backend.py
  - apps/api/src/ocrrag_api/jobs_conformance.py
  - apps/api/src/ocrrag_api/job_registry.py
  - apps/api/src/ocrrag_api/routes/jobs.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/test_jobs_journal.py
  - apps/api/tests/test_jobs_backend.py
  - apps/api/tests/test_jobs_pg.py
  - apps/api/tests/test_jobs_stream.py
  - apps/api/tests/test_api.py
  - .env.example
  - docs/adr/0073-production-topology.md
  - docs/multi-node.md
  - docs/plans/production.md
  - docs/tasks/b4-jobs-pg.md
  - docs/tasks/README.md
depends_on: [b3-blobs-pg]
status: done
dod:
  - two-nodes-claim-without-double-run
  - fenced-writes-refuse-stale-owner
  - admission-global-under-concurrency
  - cancel-visible-across-nodes
  - ledger-conformance-both-backends
  - conformance-test-skips-without-pg
---

# b4-jobs-pg: задания → Postgres (`OCRAG_JOBS_BACKEND=file|pg`)

## Зачем

Файловый журнал заданий живёт на узле, который принял работу: второй узел не видит
очередь, упавший узел оставляет задание без владельца, а `MAX_PENDING_JOBS` считается
на процесс. Для N узлов задания должны быть общими, а захват — атомарным
(`docs/plans/production.md`, B4; ADR-0073 §4).

## Границы

- Входит: `jobs`-таблица Postgres (`payload jsonb` = журнал v2 один-в-один + колонки
  транспорта: `subject`, `state`, `retry_of`, `created_at`, `lease_until`, `lease_owner`);
  захват `FOR UPDATE SKIP LOCKED` в транзакции с `attempts += 1`; lease 30 с + heartbeat
  писателя каждые 5 с; sweeper (каждые 5 с): истёкшие `running` → `queued` (единицы
  `running` → `pending`), очередь при `attempts >= MAX_ATTEMPTS` → честный `failed`;
  `cancel_requested` — кросс-узловый через jsonb-флаг + немедленный стоп на владельце;
  `MAX_PENDING_JOBS` — глобальный счётчик под `pg_advisory_xact_lock` внутри транзакции
  допуска; fencing: каждая запись узла-владельца — `UPDATE ... WHERE id AND state='running'
  AND lease_owner=:node`, отказ → запись отбрасывается без перезаписи; `OCRAG_JOBS_IMPORT`
  (каталог с file-журналом → idempotent upsert, как `OCRAG_KEYS_IMPORT`); общий
  conformance-контракт для файлового и pg-ledger'ов.
- Не входит: B5 (compose.multi.yaml), B6 (двухузловый e2e в CI), новые сервисы,
  параллелизм внутри одного ingest (один-в-один семантика ADR-0033/0037 сохраняется).
- Отклонение от плана: отдельной таблицы `job_units` нет — ledger живёт в `payload
  jsonb` тем же документом, что и файловый журнал, и каждое изменение (единица, прогресс)
  пишется одной транзакцией вместе с работой. Нормализация единиц создала бы второе
  место для расхождения и не дала бы ни одного запроса, которого нет (захват — по
  `jobs.state`). Документировано в ADR-0073 и production.md.

## Решения по ходу

- pg-режим — read-through: `get/list` читают БД (не кэш), локальный словарь остаётся
  рабочим множеством узла; `get/list` стали async (routes/SSE обновлены).
- Отмена: владелец ставит флаг в payload и обрывает свой cancel scope немедленно;
  чужие узлы ставят тот же флаг безоговорочно (`flag_cancel`, jsonb_set) и немедленного
  эффекта для `queued`-задания (атомарный `UPDATE ... WHERE state='queued'`). Узел-владелец
  узнаёт об отмене на ближайшем heartbeat (≤ 5 с) — потоки длиннее heartbeat не рвутся.
- Истечение lease ≠ немедленное requeue мимо корректности: `requeue_expired` и сбойные
  `queued` обрабатываются одним sweeper'ом с guarded `UPDATE ... WHERE lease_until < now()`.
- Глобальный допуск: `admit()` — advisory lock + `count(*)` + `INSERT` в одной транзакции;
  локальный `local_pending` игнорируется в pg и используется в file-режиме.
- Файловый режим и `jobs_root=None` ведут себя байт-в-байт как до B4; claim/sweep/
  heartbeat существуют только при `supports_leases`.

## Проверено (2026-11-07)

- В этой песочнице нет Postgres и нет CPython ≥ 3.12 (uv не может скачать managed
  Python с github.com), поэтому проверка шла в копии репозитория с `requires-python
  = ">=3.11"` (единственный PEP 695 в дереве — `packages/core/.../tracing.py` и
  `apps/api/.../audit.py` — локально адаптированы только в копии). Реальный стек
  проекта — Python 3.12/3.13 в CI; правки под 3.11 не попадают в репозиторий.
- Встроенный PostgreSQL 16.2 (пакет `pgserver` из PyPI) поднят в копии:
  `OCRAG_JOBS_PG_DSN=... uv run pytest -m "integration and postgres" apps/api/tests/test_jobs_pg.py`
  — **11 passed**: conformance, FIFO-CLAIM, fencing устаревшего писателя, sweeper
  (requeue + give-up на MAX_ATTEMPTS), точный глобальный лимит допуска, heartbeat +
  кросс-узловый cancel-флаг, атомарная отмена queued, импорт журнала (идемпотентность
  + requeue незавершённых) и сквозной путь «submit → admission → claim → heartbeat →
  терминальная запись» через `JobRegistry.open` с pg-ledger.
- Без DSN и без `CI` pg-тесты — **11 skipped** (skip-политика как у keys_pg). С `CI=true`
  недоступная БД — fail, как и ключевые тесты.
- Не помеченные (бегут всегда): `test_jobs_journal.py` (conformance файлового журнала),
  `test_jobs_backend.py` (выбор бэкенда, DDL-probe на фейке, импорт-параметр),
  `test_jobs_recovery.py`/`test_jobs_stream.py`/`test_api.py` после await-правок
  async `get`/`list` — зелёные.
- Полный непомеченный прогон `apps/api/tests/` даёт те же 4 падения, что и чистый HEAD
  (`test_ask_stream_speaks_in_order_and_ends_with_the_whole_answer` и три в
  `test_ask_stream.py`) — воспроизводятся без B4, к журналу заданий отношения не имеют.
- `scripts/size_check.py` — реестр < 500 строк; ruff clean; `docs_check` clean.
- Известный остаток: registry-level двухузловой e2e не пишется (недетерминированность
  пробуждения claim-цикла); кластерные свойства доказаны на уровне журнала.
  CI (integration job, pg16 на 127.0.0.1:55432) подхватит `test_jobs_pg.py` без
  изменений workflow.
