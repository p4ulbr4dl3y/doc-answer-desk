---
id: s4-state-keys-to-services
owner: arena
scope:
  - services/src/ocrrag_services/keys/__init__.py
  - services/src/ocrrag_services/keys/model.py
  - services/src/ocrrag_services/keys/store.py
  - services/src/ocrrag_services/keys/audit.py
  - services/src/ocrrag_services/keys/backend.py
  - services/src/ocrrag_services/keys/pg.py
  - services/src/ocrrag_services/keys/pg_schema.py
  - services/src/ocrrag_services/keys/paths.py
  - services/tests/test_keys.py
  - services/tests/test_keys_pg.py
  - apps/api/src/ocrrag_api/auth.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/routes/keys.py
  - apps/api/src/ocrrag_api/routes/errors.py
  - apps/api/src/ocrrag_api/routes/health.py
  - apps/api/tests/test_isolation.py
  - apps/api/pyproject.toml
  - docs/tasks/s4-state-keys-to-services.md
  - docs/tasks/README.md
depends_on: [s3-state-jobs-to-services]
status: done
dod:
  - split-under-500-lines
  - api-keeps-auth-only
  - openapi-unchanged
  - last-admin-both-backends
  - size-budget
  - docs-index-fresh
---

# s4-state-keys-to-services: ключи `apps/api` → `services` (move + разрезание)

## Зачем

Ключи и аудит доступа (~1.3k строк) жили в HTTP-адаптере: `keys.py` (537 строк, сверх
бюджета `size_check`), file- и pg-бэкенды, выбор бэкенда, аудит. Это durability-слой
(ADR-0073 §3, ADR-0041), не транспорт.

## Границы

- Входит: `git mv` `keys_backend.py`/`keys_pg.py`/`keys_pg_schema.py`/`audit.py` в
  `services/src/ocrrag_services/keys/`; `keys.py` разрезан на `model.py` (DTO,
  TTL-константы, `mint_secret`/`digest_of`/`hint_of`, ошибки, `_clean_*`,
  `max_key_ttl_days`, `validate_key_ttl_configuration`) и `store.py` (`KeyStore`);
  новый `paths.py` (`OCRAG_KEYS_FILE`, `DEFAULT_KEYS_PATH`, `default_keys_path`) и
  фасад `__init__.py`; `DEFAULT_KEYS_PATH` из удалённого `data_paths.py` переезжает сюда;
  тесты ключей — в `services/tests/`; `apps/api` теряет зависимости `psycopg`/`psycopg-pool`.
- Не входит: переезд `auth.py` (HTTP authN: bearer/refresh/CSRF — остаётся, ADR-0021);
  переезд `ratelimit`/`edge`/`audit`-слоя; OpenAPI (имена `Key*` в DTO те же).

## Решения по ходу

- Инвариант «последний админ» и audit перенесены без единой правки логики;
  pg-путь сохраняет `pg_advisory_xact_lock(hashtext('ocrrag:keys'))` вокруг
  read-compute-write (паритет file/pg по last-admin — конформианс `test_keys_pg.py`).
- `keys_pg_schema.py` реиспользовал file-валидацию через `KeyStore.open` для импорта
  `keys.json` — теперь импортирует её из `.store` (тот же контракт, один путь чтения).
- Тест `test_a_slow_fsync_does_not_stall_the_event_loop` переведён на monkeypatch
  `ocrrag_services.keys.store.os.fsync` (бывший `ocrrag_api.keys.os.fsync`).
- PEP 695-дженерик `read_audit_tail[ModelT: BaseModel]` переехал как есть — репозиторий
  остаётся на Python ≥ 3.12.
- `apps/api` больше не зависит от `psycopg`: `tests/test_db_roles.py` (sec3, negative 12)
  по-прежнему импортирует psycopg — он берётся из окружения workspace через
  `ocrrag-services` (декларирует `psycopg[binary]`); рантайм API драйвера не тянет.

## Проверено (2026-11-08)

- Копия репозитория с `requires-python = ">=3.11"`: полный непомеченный прогон —
  **21 failed / 2015 passed**, множество падений совпадает с чистым HEAD (см. s3);
  новых — ноль. В частности, `test_keys.py` зелёный, `test_isolation.py` зелёный.
- `keys.py` больше не существует; `model.py`/`store.py`/`pg.py`/`pg_schema.py`/`backend.py`
  — все < 500 строк; baseline `size_check.json` не растёт и не пополняется.
- `python3 -m compileall` чист на всём дереве, кроме двух известных 3.12-only файлов.
- OpenAPI не менялся; `apps/web/src/api/schema.d.ts` не перегенерировался (дрейфа нет).
- pg-негативный last-admin на живой Postgres в песочнице не перезапускался
  (нет контейнера); CI job `integration` (pg16, :55432) подхватит `test_keys_pg.py`.
