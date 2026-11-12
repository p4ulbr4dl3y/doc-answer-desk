---
id: b2-keys-pg
owner: arena
scope:
  - apps/api/src/ocrrag_api/keys.py
  - apps/api/src/ocrrag_api/keys_pg.py
  - apps/api/src/ocrrag_api/keys_pg_schema.py
  - apps/api/src/ocrrag_api/keys_backend.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/auth.py
  - apps/api/src/ocrrag_api/routes/errors.py
  - apps/api/src/ocrrag_api/routes/keys.py
  - apps/api/src/ocrrag_api/routes/health.py
  - apps/api/pyproject.toml
  - apps/api/tests/test_keys.py
  - apps/api/tests/test_keys_pg.py
  - uv.lock
  - .env.example
  - docs/adr/0073-production-topology.md
  - docs/multi-node.md
  - docs/plans/production.md
  - docs/tasks/b2-keys-pg.md
  - docs/tasks/README.md
depends_on: [b1-session-pg]
status: done
dod:
  - keystore-protocol-async-uniform
  - pg-ddl-idempotent
  - last-admin-transactional-across-replicas
  - audit-in-same-transaction
  - backend-env-selection
  - one-shot-import-flag
  - conformance-test-skips-without-pg
---

# b2-keys-pg: ключи и аудит → Postgres

> Статус `doing` сохранён. Сверка текущего кода, ранее записанных проверок и
> оставшихся подтверждений — `docs/audits/2026-11-10-production-b1-b3.md`. Ниже
> сохранён исторический scope; пути и решения могли измениться.

## Зачем

`keys.json` + `audit.jsonl` (ADR-0041) живут на диске узла: на N репликах ключи расходятся,
счётчики использования теряют события, а аудит пишется с задержкой и без гарантий у
второй копии. По `docs/plans/production.md` (B2) состояние переезжает в общую Postgres —
туда же, где `sessions`/`session_events` после B1.

## Границы

- Входит: `PgKeysStore` (`apps/api/src/ocrrag_api/keys_pg.py`) — те же операции, что у
  файлового `KeyStore`; идемпотентный DDL (`keys`, `key_audit`); единый async-протокол
  `KeyStoreLike` (файловый store тоже становится async-везде, bodies без изменений);
  выбор бэкенда `OCRAG_KEYS_BACKEND=file|pg`, DSN — `OCRAG_KEYS_DSN`, одноразовый импорт
  `keys.json` по `OCRAG_KEYS_IMPORT` (идемпотентно, `ON CONFLICT (id) DO NOTHING`);
  схемы правок: revoked/last-admin/audit в одной транзакции с advisory lock.
- Не входит: rate-limit buckets (in-memory, осознанно), `keys.json` как формат на диске
  (остаётся дефолтом), B3/B4, смена формата audit для клиентов API.

## Решения по ходу

- Пакет не новый: `KeyStore` живёт в `apps/api`, PG-двойник — там же
  (`keys_pg.py` операции + `keys_pg_schema.py` DDL/row-mapping/import; лимит размера
  модуля (500 строк, ADR-0057) вынудил split). psycopg объявлен зависимостью `apps/api`.
- Единый async-API у обоих бэкендов (иначе call-sites форкают поведение); sync public
  read-методы `KeyStore` (`list/by_digest/get/stale`) стали `async` (bodies те же).
  Исключение — счётчик отказов: litestar exception handlers синхронны, `count_refusal`
  остался синхронным; PG-бэкенд реализует его через выделенное sync-соединение с
  `statement_timeout=2000`, best-effort (это метрика, не решение).
- «Последний админ» через `pg_advisory_xact_lock(hashtext('ocrrag:keys'))` внутри каждой
  мутирующей транзакции — корректно на нескольких репликах; аудит пишется в той же
  транзакции (отклонение от файлового «аудит — best effort»: неатомарный аудит недопустим).
- Счётчики `usage_*` — колонки integer, `UPDATE ... SET x = x + 1` на каждый запрос
  (файловый flush-интервал 5 c в PG не нужен); потеря последних секунд исчезновения не
  имеет — транзакция на каждый запрос.
- `OCRAG_KEYS_IMPORT` — только при старте, лог + счётчик, без audit-строк (это миграция,
  не действие); вставка идемпотентна (`ON CONFLICT (id) DO NOTHING`), секреты/digest/
  счётчики/сроки переносятся как есть; весь импорт — одна транзакция (упавший импорт
  откатывается целиком).
- Мутации читают строку внутри своей транзакции (`SELECT … FOR UPDATE` под advisory
  lock), поэтому read-compute-write на нескольких репликах не теряет обновления
  (lost update) — файловый мьютекс процесса заменяется блокировкой БД.
- Conformance `test_keys_pg.py`: маркеры `integration,postgres`, probe-skip как у
  session-pg (`CI=true` или явный DSN ⇒ unreachable = failure); per-run префикс actor,
  cleanup — два DELETE по префиксу; last-admin-эксклюзивность требует отсутствия чужих
  живых админов, иначе тест skip'ается (на CI Postgres чистый — работает).

## Результаты проверки (2026-11-12)

Одноразовый `pgvector/pgvector:pg16` (PostgreSQL 16.15), роли созданы `scripts/db_roles.sql`,
DSN — локальный `127.0.0.1:55432`; production не использовался.

- `pytest packages/session-pg/tests services/tests/test_keys_pg.py services/tests/test_blob_pg.py`
  -> 37 passed, 0 skipped;
- отдельный прогон `services/tests/test_keys_pg.py` -> 13 passed, включая
  `test_two_replicas_racing_to_revoke_the_last_two_admins_lose_cleanly`;
- CI-джоба `integration` уже поднимает Postgres и выполняет `make test-integration`.

Не проверено здесь: общий FS mount на нескольких машинах и параллельные реальные `ask` —
это отдельные сценарии, в DoD не входят.
