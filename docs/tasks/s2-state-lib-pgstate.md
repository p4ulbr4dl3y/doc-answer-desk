---
id: s2-state-lib-pgstate
owner: arena
scope:
  - packages/lib-pgstate/pyproject.toml
  - packages/lib-pgstate/src/ocrrag_lib_pgstate/__init__.py
  - packages/lib-pgstate/src/ocrrag_lib_pgstate/probe.py
  - packages/lib-pgstate/src/ocrrag_lib_pgstate/dsn_policy.py
  - packages/lib-pgstate/tests/test_dsn_policy.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/store.py
  - packages/session-pg/pyproject.toml
  - packages/session-pg/src/ocrrag_session_pg/log.py
  - packages/session-pg/tests/test_pg_log.py
  - services/pyproject.toml
  - services/src/ocrrag_services/blobs.py
  - services/src/ocrrag_services/jobs/pg.py
  - services/src/ocrrag_services/jobs/pg_schema.py
  - services/src/ocrrag_services/keys/pg.py
  - services/src/ocrrag_services/keys/pg_schema.py
  - apps/api/pyproject.toml
  - apps/api/src/ocrrag_api/app.py
  - docs/tasks/s2-state-lib-pgstate.md
  - docs/tasks/README.md
depends_on: [s1-state-lib-fsutil]
status: done
dod:
  - one-pg-bootstrap
  - fail-closed-probe
  - dsn-policy-in-pgstate
  - size-budget
  - docs-index-fresh
---

# s2-state-lib-pgstate: один pg-bootstrap вместо пяти копий

## Зачем

«sync connect (`connect_timeout=5`) + `options=PG_CONNECTION_OPTIONS` + идемпотентный DDL +
fail-closed при недоступном DSN» был продублирован в jobs/keys/blobs/session-pg (и в
пятом смысле — в plugin-store-pgvector со своим `install_schema`); `dsn_policy.py`
(отказ старта при пароле из публичных примеров) жил в HTTP-слое без нужды. Каждая копия
расходилась по таймаутам и сообщениям об ошибке.

## Границы

- Входит: пакет `ocrrag-lib-pgstate` (зависит только от `ocrrag-core`): `sync_probe`
  (lazy `psycopg`, применяет DDL по порядку, `check(conn)` — опциональная проверка схемы,
  любое исключение → `ConfigError(f"{unavailable} ({exc})")`), `CONNECT_TIMEOUT`,
  `assert_databases_are_not_public_secrets`; `dsn_policy.py` переехал сюда же (`git mv`);
  перевод `jobs_backend`/`blobs`/`keys_backend`/DDL-модулей на общий probe;
  `session_pg` оставил async startup-DDL как есть (probe — sync by design, ADR закрывает).
- Не входит: async-путь `session-pg` (другой failure mode, отдельное решение),
  `plugin-store-pgvector.install_schema` (контракт плагина не трогаем), семантика DDL
  (`IF NOT EXISTS` и порядок statements сохранены).

## Решения по ходу

- Сообщения об ошибках переформулированы (`"... недоступна; check ..."`), но все
  подстроки, на которые смотрят тесты и релизные заметки (`OCRAG_JOBS_DSN`,
  `OCRAG_KEYS_DSN`, `OCRAG_BLOBS_DSN`, `postgres jobs backend`, …), сохранены.
- `keys_backend` оборачивает `ConfigError` от probe в `KeyInvalid` (тот же тип, что и
  раньше) — HTTP-маппинг ошибок не меняется.
- `test_log.py` в session-pg переименован в `test_pg_log.py`: одноимённые тестовые
  модули (`session-jsonl/tests/test_log.py`) ломают сборку pytest 9 в prepend-режиме
  (`ImportPathMismatchError`); отдельная находка, чинилась переименованием одного файла.
- После переноса слоёв (s3/s4) новые нарушения `ARCH035`/`ARCH005`/`ARCH016` в
  `services/**` устранены: `PG_CONNECTION_OPTIONS` реэкспортирован из корня
  `ocrrag_core` (services импортируют только публичную поверхность, ADR-0076/ARCH035),
  голые `assert` заменены явными `RuntimeError`, `except Exception: pass` в
  best-effort счётчике keys — на `logger.debug(..., exc_info=True)`.

## Проверено (2026-11-08)

- Копия репозитория с `requires-python = ">=3.11"`: полный прогон — **21 failed /
  2015 passed**, ровно множество падений чистого HEAD (см. s1); новых — ноль.
- `scripts/arch_check.py` на той же копии: **0 нарушений** (на HEAD было 6, после
  переезда слоёв стало 14, после устранения — 0; среди устранённых и pre-existing
  `blobs.py`/`session-pg`/`plugin-store-pgvector`).
- `test_dsn_policy.py` переезжал вместе с модулем (import → `ocrrag_lib_pgstate`).
- pg-интеграционные тесты (jobs/keys) в этой песочнице не перезапускались: миграционный
  diff их файлов ограничен импортами (см. s3/s4); интеграционный job CI их подхватит.
