---
id: b6-multi-node-integration
owner: arena
scope:
  - apps/api/src/ocrrag_api/keys_backend.py
  - apps/api/src/ocrrag_api/keys_pg.py
  - apps/api/src/ocrrag_api/keys_pg_schema.py
  - apps/api/src/ocrrag_api/jobs_backend.py
  - apps/api/src/ocrrag_api/jobs_pg.py
  - apps/api/src/ocrrag_api/jobs_pg_schema.py
  - apps/api/tests/test_keys_pg.py
  - apps/api/tests/test_schema_bootstrap.py
  - services/src/ocrrag_services/blobs.py
  - packages/session-pg/src/ocrrag_session_pg/log.py
  - packages/session-pg/tests/test_pg_log.py
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/schema.py
  - docs/multi-node.md
  - docs/plans/production.md
  - docs/tasks/b6-multi-node-integration.md
depends_on: [b5-deploy-docs]
status: done
dod:
  - concurrent-cold-start-survives
  - integration-suite-collects
  - keys-race-test-is-order-independent
  - multi-node-doc-claims-match-code
---

# b6-multi-node-integration: холодный старт N реплик и честный integration-прогон

## Зачем

Двухузловой прогон вскрыл три дефекта, которых не видел ни один unit-тест:

1. Две реплики, стартующие одновременно на пустой базе, гоняются за
   `CREATE TABLE IF NOT EXISTS`. PostgreSQL не делает эту форму идемпотентной при
   конкурентном выполнении: обе транзакции проходят проверку каталога, одна получает
   `UniqueViolation` на `pg_type_typname_nsp_index`. `compose.multi.yaml` поднимает
   реплики именно так, а `docs/multi-node.md` обещал, что это безопасно. Вживую:
   3 запуска из 3 — одна реплика падала (`postgres keys backend is unavailable`).
2. `make test` и `make test-integration` не собираются: два модуля с именем
   `test_log.py` (`session-jsonl` и `session-pg`) при import-mode `prepend` дают
   `import file mismatch`.
3. `test_two_replicas_racing_to_revoke_the_last_two_admins_lose_cleanly` зависел от
   порядка: предыдущий тест оставлял живого админа, и гонка видела трёх админов.

## Границы

- Входит: сериализация DDL при старте под `pg_advisory_xact_lock(hashtext('ocrrag:schema'))`
  во всех pg-бэкендах, которые стартуют на узле (keys, jobs, blobs, sessions, store);
  переименование конфликтующего теста; изоляция теста гонки админов; интеграционный
  тест на одновременный холодный старт нескольких реплик; правка обещаний в
  `docs/multi-node.md`.
- Не входит: Alembic, отдельный шаг миграции, изменение схемы, HA-проектирование.

## Решение

Один и тот же advisory-lock key (`ocrrag:schema`) берётся перед DDL в той же
транзакции. Лок держится до commit: вторая реплика ждёт, затем видит готовые таблицы и
`IF NOT EXISTS` превращается в no-op. Это не глобальный лок на работу приложения —
только на короткий bootstrap.

## DoD

- `test_schema_bootstrap.py` поднимает несколько реплик одновременно на пустых таблицах:
  все проходят, ни одна не падает на `UniqueViolation`.
- `make test` собирает тесты; `make test-integration` (с Postgres) зелёный.
- Тест гонки админов проходит и отдельно, и после теста, оставляющего админа.
- `docs/multi-node.md` больше не обещает «DDL сериализуется сам».

## Проверка

- `pytest -m integration` на локальном PostgreSQL 17 + pgvector: 76 passed, 8 skipped.
- `test_schema_bootstrap.py`: 3 раунда, обе реплики одновременно; до фикса ручной
  репро давал 3 падения из 3, после — 3 из 3 живы.
- Ручной двухпроцессный e2e (20 проверок): ключ с A аутентифицируется на B, отзыв на B
  закрывает A, загрузка/job с A видны на B, одинаковый blob дедуплицирован один раз,
  сессия видна с обоих узлов.
- `ruff format --check` и `ruff check` чистые.

## Внешние красные гейты (не в scope)

`make check` на `main` уже красный: 25 нарушений `arch_check.py` (ARCH005/009/016),
`keys.py` 537 строк вне baseline, 17 ошибок `typecheck` и `test_dsn_policy` (пароль
`short` — подстрока слова `shorter`); плюс падающие ask-stream/rate-limit тесты и
дубли ID в ADR (docs-check). На ветке эти же проверки дают ровно те же ошибки, новых
нет.
