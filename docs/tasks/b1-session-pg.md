---
id: b1-session-pg
owner: arena
scope:
  - packages/session-pg/src/ocrrag_session_pg/log.py
  - packages/session-pg/src/ocrrag_session_pg/__init__.py
  - packages/session-pg/pyproject.toml
  - packages/session-pg/tests/
  - services/src/ocrrag_services/journal.py
  - services/src/ocrrag_services/sessions.py
  - services/src/ocrrag_services/__init__.py
  - services/pyproject.toml
  - services/tests/test_journal_backend.py
  - scripts/arch_check.py
  - packages/core/tests/test_arch_rules.py
  - uv.lock
  - .env.example
  - docs/ARCHITECTURE.md
  - docs/tasks/b1-session-pg.md
depends_on: []
status: done
dod:
  - session-store-protocol
  - pg-ddl-idempotent
  - backend-env-selection
  - arch-rules-admit-session-pg
  - conformance-test-skips-without-pg
  - integration-ci-runs-pg-tests
---

# b1-session-pg: журнал сессий в Postgres

> Статус `doing` сохранён. Сверка текущего кода, ранее записанных проверок и
> оставшихся подтверждений — `docs/audits/2026-11-10-production-b1-b3.md`. Ниже
> сохранён исторический scope; пути и решения могли измениться.

## Зачем

JSONL-журнал (`packages/session-jsonl`) живёт на локальном диске узла: на N репликах чата
каждый узел пишет свою копию, и диалог «теряется» при переходе на другой узел
(`docs/plans/production.md`, Дорожка B). По `docs/adr/0073-production-topology.md` §3 выбор
бэкенда — конфигурация, а не форк кода.

## Границы

- Входит: пакет `packages/session-pg` (`PgSessionLog` — зеркало API `SessionLog` поверх
  протокола `SessionStore`), идемпотентный DDL `sessions`/`session_events`, выбор бэкенда в
  композиции services (`OCRAG_SESSIONS_BACKEND=jsonl|pg`, по умолчанию `jsonl`),
  `OCRAG_SESSIONS_DSN`, arch-правила admit для второго session-адаптера, conformance-тесты
  с маркером `postgres`.
- Не входит: перенос `keys.json` (это b2), blobs (b3), jobs (b4); смена имени env var
  `OCRAG_SESSIONS` у CLI (занято для пути к журналу); алиасы/миграции чувствительности.

## Решения по ходу

- Имя бэкенда-env: `OCRAG_SESSIONS_BACKEND` (`OCRAG_SESSIONS` уже занят CLI под путь к
  журналу, `docs/CLI.md`).
- DSN по умолчанию — loopback compose (`postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag`),
  как `LOCAL_DSN` у `plugin-store-pgvector`; переопределяется `OCRAG_SESSIONS_DSN`.
- Таблицы создаются идемпотентным DDL при первом обращении (как `schema.install_schema` у
  pgvector-плагина; ADR-0073 §10) — никакого отдельного мигратора.
- Заголовок дублируется в таблице `sessions` (проекция для листинга) и в `session_events`
  (источник истины) в одной транзакции; `effective_title` пересчитывается на чтении.
- Транзакция: строка `sessions ... FOR UPDATE` + `max(seq)` — сериализация писателей без
  `flock`; частичных строк не бывает, поэтому crash-tail-допуск из JSONL-логa не нужен.
- `packages/session-pg` зависит от `ocrrag-session-jsonl` (события, протокол, константы) —
  дублирование event-моделей неприемлемо.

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
