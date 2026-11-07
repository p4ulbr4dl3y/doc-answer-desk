---
id: sec3-db-boundary
owner: arena
scope:
  - scripts/db_roles.sql
  - scripts/backup.sh
  - scripts/restore.sh
  - docker-compose.yml
  - docker-compose.override.yml
  - compose.multi.yaml
  - packages/core/src/ocrrag_core/postgres.py
  - apps/api/src/ocrrag_api/keys_backend.py
  - apps/api/src/ocrrag_api/jobs_backend.py
  - apps/api/src/ocrrag_api/dsn_policy.py
  - services/src/ocrrag_services/
  - packages/session-pg/src/ocrrag_session_pg/log.py
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/
  - apps/api/tests/
  - services/tests/
  - packages/core/tests/
  - packages/plugin-store-pgvector/tests/
  - Makefile
  - .env.example
  - README.md
  - docs/multi-node.md
  - docs/plans/production.md
  - docs/SECURITY.md
  - docs/tasks/sec3-db-boundary.md
  - docs/tasks/README.md
depends_on: [sec0-hardening-zeros]
status: doing
dod:
  - roles-separated-per-domain
  - db-port-not-published-by-default
  - statement-and-lock-timeouts
  - tls-mode-documented
  - backup-runs-as-admin-role
  - negative-test-12
---

# sec3-db-boundary: роли, публикация порта, таймауты, TLS к Postgres

## Зачем

F-02 и инфраструктурная часть F-01: отдельные доменные роли ограничивают последствия
утечки DSN; DB не должна публиковать host port в production topology. App-роль не должна
создавать схемы, расширения или выдавать grants.

Решение: `docs/adr/0074-security-hardening.md` §2 и §8; опора на ADR-0073 §2 (один
Postgres для разделяемого состояния — доступ разделён ролями, новых сервисов нет).

## Границы и решения

- `scripts/db_roles.sql` — операторский, идемпотентный bootstrap/migration: создаёт
  `ocrrag_admin`, `ocrrag_store`, `ocrrag_state`, `ocrrag_keys`, `ocrrag_audit`, расширение
  pgvector и все схемы `store`, `state`, `keys`, `audit`. Переносит прежние application
  tables из `public`, где они есть, и восстанавливает grants.
- `ocrrag_store` владеет runtime доступом к корпусу; `ocrrag_state` — сессиям, jobs и
  blobs; `ocrrag_keys` — таблице ключей и append-only записи в `audit.key_audit`;
  `ocrrag_audit` — insert-only роль для аудита; `ocrrag_admin` — операторская роль для
  миграции и backup/restore. Схемы и роли нужны и в single-node compose: исключения с
  общей runtime-ролью для production нет.
- App tables создаются соответствующими app-ролями после bootstrap. `audit.key_audit`
  создаётся только скриптом оператора; приложение при отсутствии bootstrap отказывает с
  понятным сообщением. Все схемы должны существовать до старта приложения.
- Отдельные DSN заданы для store, state (sessions/jobs/blobs) и keys. Pipeline spec не
  хранит DSN; `OCRAG_STORE_DSN` перекрывает DSN из конфигурации store.
- Базовый `docker-compose.yml` и `compose.multi.yaml` не публикуют порт PostgreSQL.
  `docker-compose.override.yml` — только dev convenience, `127.0.0.1:55432:5432`.
- PG-клиенты задают connection-level `statement_timeout=120s`, `lock_timeout=5s`,
  `idle_in_transaction_session_timeout=60s`; server-wide Postgres config не меняется.
- Для внешней БД документирован `sslmode=verify-full` с доверенным `sslrootcert`;
  `sslmode=disable` допустим только в изолированной compose-сети.
- Backup/restore используют `ocrrag_admin`, архивируют app schemas и затем применяют
  роли/grants повторно после restore.

## Реализация и статус проверки

Код, Compose, bootstrap и отрицательный интеграционный тест добавлены. `make test-integration`
перед запуском тестов выполняет bootstrap; при необходимости DSN и role passwords можно
переопределить переменными окружения.
`apps/api/tests/test_db_roles.py` проверяет, что `ocrrag_keys` не может читать
`store.chunks`; `dsn_policy` и отдельные тесты проверяют DSN override и role policy.
Документация `.env.example`, `docs/multi-node.md`, `docs/plans/production.md` и
`docs/SECURITY.md` согласована с реализацией.

Static checks прошли: `git diff --check`, `bash -n` для backup/restore, Python syntax для
изменённых Python-файлов, YAML parse для Compose/CI/spec, PostgreSQL SQL parse (psql
metacommands исключены), а также проверка task metadata/index и ADR ссылок. Полный docs gate
не запущен: отсутствует workspace dependency `pydantic`; `pytest`, `uv` и Python 3.12 тоже
недоступны (system Python — 3.11). Docker и `psql` не установлены. Поэтому результаты
`docker compose config`, реального SQL bootstrap, negative integration test и backup/restore
ожидают отдельного прогона на Docker/Postgres-хосте.

## DoD / оставшиеся проверки

- [x] Отдельные роли и DSN по доменам реализованы.
- [x] DB host port закрыт в base и multi-node Compose; dev override loopback-only.
- [x] Statement, lock и idle-in-transaction timeouts подключены.
- [x] TLS `sslmode` задокументирован.
- [x] Backup/restore запущены от `ocrrag_admin` и работают только с app schemas.
- [x] Негативный тест роли `ocrrag_keys` против `store.chunks` добавлен.
- [ ] Проверить SQL/YAML/shell syntax и выполнить доступные lint, typecheck, unit tests.
- [ ] На PostgreSQL проверить bootstrap, grants, negative test, backup и restore.
- [ ] Убедиться, что `docker compose config` base/multi не публикует 5432.
- [ ] После успешных проверок обновить статус F-01/F-02 и этой задачи на complete.
