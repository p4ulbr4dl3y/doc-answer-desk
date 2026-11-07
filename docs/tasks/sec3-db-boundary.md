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
  - apps/api/src/ocrrag_api/keys_backend.py
  - apps/api/src/ocrrag_api/jobs_backend.py
  - services/src/ocrrag_services/blobs.py
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/settings.py
  - .env.example
  - apps/api/tests/
  - services/tests/
  - docs/multi-node.md
  - docs/plans/production.md
  - docs/SECURITY.md
  - docs/tasks/sec3-db-boundary.md
  - docs/tasks/README.md
depends_on: [sec0-hardening-zeros]
status: planned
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

F-02 и F-01 (инфраструктурная часть): одна роль Postgres держит корпус, ключи, сессии,
задания и блобы, поэтому утечка любого DSN отдаёт всё сразу; порт БД опубликован на
`127.0.0.1:55432` в основном compose.

Решение: `docs/adr/0074-security-hardening.md` §2 и §8; опора на ADR-0073 §2 (одна
Postgres на всё разделяемое — роли делят доступ внутри неё, сервисов не добавляется).

## Границы

- Входит: идемпотентный DDL ролей и грантов (`scripts/db_roles.sql`): `ocrrag_store`,
  `ocrrag_state`, `ocrrag_keys`, `ocrrag_audit` (append-only), `ocrrag_admin` (`BYPASSRLS`,
  миграции и бэкап); отдельные DSN в env для каждого бэкенда; публикация 5432 переезжает в
  `docker-compose.override.yml` (dev-only); `statement_timeout`, `lock_timeout`,
  `idle_in_transaction_session_timeout` на уровне пула каждого бэкенда; документированный
  `sslmode` для удалённой БД.
- Не входит: RLS и owner-колонка (`sec6-tenancy-acl`), журнал операций (`sec7-audit-trail`),
  отказ на дефолтный пароль (`sec0-hardening-zeros`).

## Решения по ходу

- Роли создаёт оператор скриптом, а не приложение при старте: приложение не должно иметь
  право выдавать гранты. В профиле A допустима одна роль — тогда скрипт просто не
  запускается, а `docs/multi-node.md` называет это принятым риском.
- Таймауты — на соединение, а не в `postgresql.conf`: контейнер БД остаётся неизменным.
- Бэкап/восстановление (`scripts/backup.sh`, `restore.sh`) переходят на `ocrrag_admin`;
  проверка — часть DoD, иначе бэкап молча перестанет работать.

## DoD

- Тест 12 из плана: роль `ocrrag_keys` не читает таблицу чанков (маркер
  `integration,postgres`, probe-skip как в `b2-keys-pg`).
- `docker compose config` основного файла не публикует 5432; `make test-integration` зелёный.
- Статусы F-01, F-02 обновлены в `docs/SECURITY.md`; раздел в `docs/multi-node.md`.
