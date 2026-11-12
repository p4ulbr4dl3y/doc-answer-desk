---
id: b3-blobs-pg
owner: arena
scope:
  - services/src/ocrrag_services/blobs.py
  - services/src/ocrrag_services/service.py
  - services/pyproject.toml
  - services/tests/test_blob_pg.py
  - services/tests/test_blobs_backend.py
  - uv.lock
  - .env.example
  - docs/adr/0073-production-topology.md
  - docs/multi-node.md
  - docs/plans/production.md
  - docs/tasks/b3-blobs-pg.md
  - docs/tasks/README.md
depends_on: [b2-keys-pg]
status: done
dod:
  - both-variants-documented
  - pg-ddl-idempotent
  - blob-store-conformance
  - backend-env-selection
  - conformance-test-skips-without-pg
---

# b3-blobs-pg: блобы загрузок → общий fs mount или Postgres (`OCRAG_BLOBS=fs|pg`)

> Статус `doing` сохранён. Сверка текущего кода, ранее записанных проверок и
> оставшихся подтверждений — `docs/audits/2026-11-10-production-b1-b3.md`. Ниже
> сохранён исторический scope; пути и решения могли измениться.

## Зачем

Загрузки лежат на диске узла, который их принял: вторая реплика не отдаст такой документ
(`docs/plans/production.md`, B3). ADR-0073: нуль новых сервисов; к машине без общего
раздела нужен путь через уже обязательную Postgres.

## Границы

- Входит (B3a): документация режима `fs` для N узлов — `OCRAG_UPLOADS_ROOT` на общий
  mount (NFS/EFS/общий раздел), состав бэкапа, troubleshooting. Ноль кода.
- Входит (B3b): `BlobStorePg` в `services` (`ocrrag_services/blobs.py`) — `BlobStorage`
  поверх таблицы `blobs (digest text PK, bytes bytea, size_bytes bigint, created_at)`,
  64 МиБ предел как у fs-стора, идемпотентная схема (DDL при старте и при первом
  обращении), conformance `check_blob_store` под маркером `postgres`.
  Выбор: `OCRAG_BLOBS=fs|pg` (default `fs`), `OCRAG_BLOBS_DSN` (default — loopback
  compose). Page-кэш остаётся локальным в обоих режимах (ADR-0073 §5).
- Не входит: B4/B5/B6, блобы > 64 МиБ (bytea не для этого), S3/MinIO (пока корпус
  заметно больше нескольких ГБ — отдельное решение), перенос существующих блобов
  (fs и pg не синхронизируются: режим выбирается на деплое, перенос — вручную
  `put`-путем или офлайн-скриптом при необходимости).

## Решения по ходу

- `BlobStorePg` живёт в `services` (единственный потребитель — `PipelineService`), новый
  пакет не заводится (как `keys_pg` в apps/api в B2). services получает psycopg
  напрямую (транзитивно через ocrrag-session-pg он уже там).
- Выбор гармонизирован с B1: `OCRAG_BLOBS` + `OCRAG_BLOBS_DSN`; для `fs` ничего не
  меняется. Синхронный probe при выборе `pg` — сломанная БД останавливает сервис,
  как сломанный uploads root.
- Контракт ошибок — как у fs-стора: `PermanentError("blob <sha> is gone")` на missing
  read, `ConfigError` на пустой/огромный файл и на невалидный digest,
  `delete` возвращает bool — conformance `check_blob_store` зелёная по построению
  (проверяется в CI).
- Идемпотентность put: `INSERT ... ON CONFLICT (digest) DO NOTHING` — два узла,
  заливающие одни байты, сходятся на одном адресе.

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
