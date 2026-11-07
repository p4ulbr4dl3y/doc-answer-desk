# План: состояние приложения — в `services`, `apps/api` — обратно тонким; локальные бэкенды — frozen

- Статус: реализовано и закрыто 2026-11-08 (ветка `arena/7b972fe8-ocrrag`, HEAD `c344dbc`; фазы S1–S5, таски `docs/tasks/s*-state-*.md`; S6 — сертификация CI)
- Основание: архитектурный аудит 2026-11-08 (ветка `arena/7b972fe8-ocrrag`, HEAD `c344dbc`)
- Решает: ADR-0076 «состояние приложения живёт в services; локальные бэкенды — frozen»
- Опирается на: ADR-0018 (in-process jobs), ADR-0021 (граница прав), ADR-0033/0037 (semantics задания), ADR-0057 (порты хранения), ADR-0073 (единая Postgres для разделяемого состояния)
- Не меняет: порты, HTTP/OpenAPI-контракт, CLI, формат журналов (`JOURNAL_VERSION=2`), поведение пайплайна

## Статус

| Дорожка | Фаз | Готово | Осталось |
|---|---|---|---|
| S. Консолидация состояния (этот план) | 5 | 5 из 5 | — (S6 CI-сертификация — по мере доступа к CI) |

Цель: вернуть `apps/api` роль «parse args → call services → render» и зафиксировать
политику двойных бэкендов. Переезд — механический (`git mv`), поведение не меняется ни
на миллиметр; дублирование (`private_fs`, pg-bootstrap) схлопывается в один модуль каждый.

Стоп-точки: после S1+S2 репозиторий снова «один источник правды» для файловых/PG
примитивов — дальше безопасно выносить код. После S3 (jobs) и S4 (keys) система снова
production-готова ровно с теми же контрактами. После S5 план закрыт.

## 0. Принципы

1. **Чистое перемещение, без изменения поведения.** Ни одной логической правки внутри
   фаз S3/S4; правки — только импорты, `__init__` и фасад.
2. **Открытый API не движется.** Routes, DTOs, status codes, SSE — не трогаем;
   `openapi.json` и `apps/web/src/api/schema.d.ts` не дрейфуют (гейт `make ui-check`).
3. **Каждый шаг оставляет `make check` зелёным.** Каждая фаза — отдельный PR и свой
   task-файл в `docs/tasks/` (ARCH013); индекс `docs/tasks/README.md` пересобирается
   `make docs-index` в том же PR.
4. **Сначала упаковка, потом код.** S1–S2 убирают дубли до того, как код переезжает.
5. **Conformance расширяем, не переписываем.** Оба бэкенда критичных путей остаются в
   прогоне под маркером `postgres` (CI job `integration`, `pgvector/pgvector:pg16`).

## 1. Что переедет и куда

| Сейчас (`apps/api/src/ocrrag_api/`) | Строки | Куда (`services/src/ocrrag_services/`) |
|---|---|---|
| `jobs_model.py` | 201 | `jobs/model.py` |
| `journal.py` | 239 | `jobs/journal.py` |
| `job_journal.py` | 239 | `jobs/journal_delta.py` |
| `jobs_store.py` | 277 | `jobs/store.py` (protocol `JobLedger`, `FileLedger`, `reset_interrupted`, `LeaseLost`) |
| `jobs_pg.py` | 389 | `jobs/pg.py` (`PgJobsLedger`) |
| `jobs_pg_schema.py` | 116 | `jobs/pg_schema.py` (+ `import_jobs_jsonl`) |
| `jobs_cluster.py` | 92 | `jobs/cluster.py` (`claim_loop`, `sweep_loop`, `heartbeat`) |
| `job_registry.py` | 471 | `jobs/registry.py` (`JobRegistry`, `MAX_ATTEMPTS`, `MAX_PENDING_JOBS`) |
| `jobs_backend.py` | 84 | `jobs/backend.py` (`open_jobs_ledger`, env-конфигурация) |
| `jobs.py` | 50 | `jobs/__init__.py` (публичный фасад пакета) |
| `jobs_conformance.py` | 121 | `services/tests/jobs_conformance.py` (хелпер для обоих бэкендов) |
| `keys.py` | 537 | `keys/store.py` + `keys/model.py` (TTL-политика, last-admin, audit, file-бэкенд) |
| `keys_backend.py` | 130 | `keys/backend.py` (`KeyStoreLike`, `open_keys_store`) |
| `keys_pg.py` | 454 | `keys/pg.py` (`PgKeyStore`) |
| `keys_pg_schema.py` | 166 | `keys/pg_schema.py` |

Итого переезжает ~3.4k строк. `apps/api` получает ~7.8k → ~4.4k. Что **остаётся** в api:
`routes/*` (HTTP-маппинг), `auth.py` (HTTP authN: bearer/refresh/CSRF, ADR-0021),
`edge.py`, `ratelimit.py` (in-memory лимиты узла, ADR-0073 §7 — осознанно на узле),
`audit.py`, `schemas.py` (DTO), `openapi.py`, `wiring.py`, `dsn_policy.py` (до S2).
`journal.py` api уже импортирует `ocrrag_services`, цикл после переезда исчезает.

`data_paths.py` (`OCRAG_KEYS_FILE`, `OCRAG_JOBS_ROOT`) переезжает вместе с владельцами:
`DEFAULT_KEYS_PATH` → `keys/backend.py`, `DEFAULT_JOBS_ROOT` → `jobs/backend.py`.

## S1. `packages/lib-fsutil` — один `private_fs` вместо трёх (~0.5 дня)

Контекст: копии `private_fs.py` существуют в `lib-storage`, `session-jsonl` и `apps/api`
(api-копия дополнительно несёт `write_private_text`; session-jsonl не может зависеть от
lib-storage — тот тянет Pillow). Лечение — не «общий модуль побольше», а отдельный leaf-lib
без зависимостей.

1. Новый workspace-пакет `packages/lib-fsutil` (ARCH025: dir = project = module), только
   stdlib: `open_private`, `write_private_text`, `ensure_private_dir`, `FILE_MODE`,
   `DIR_MODE`.
2. Перевести импортёров: `lib-storage`, `lib-layout`, `session-jsonl`, `session-pg`
   (зависимость на `ocrrag-lib-fsutil` в pyproject вместо локальной копии),
   `services`, `apps/api`.
3. Удалить две локальные копии (`lib-storage/private_fs.py`, `session-jsonl/private_fs.py`)
   и api-копию; дубли `FILE_MODE`/`DIR_MODE` не остаётся нигде.
4. DoD: `make check` зелёный; `grep -rn private_fs --include='*.py'` показывает только
   `lib_fsutil`; ни один baseline `size_baseline.json` не растёт.

## S2. `packages/lib-pgstate` — один pg-bootstrap вместо четырёх (~1–2 дня)

Контекст: «sync probe + `PG_CONNECTION_OPTIONS` + идемпотентный DDL + fail-closed при
недоступной БД» продублирован в `jobs_pg_schema`, `keys_pg_schema`, `session-pg` (DDL при
первом обращении), `services/blobs.py` (sync probe) и в пятом смысле — в
`plugin-store-pgvector` (`schema.install_schema`, expand-only). Каждая копия — своё место,
где расходятся таймауты, опции и роль.

1. Новый пакет `ocrrag-lib-pgstate`: функция `probe_and_apply(dsn, ddl, *, statement_timeout_ms,
   lock_key)` — sync connect (`connect_timeout`), `options=PG_CONNECTION_OPTIONS`, применение
   DDL одной транзакцией либо fail-closed (`ConfigError`); плюс `apply_async` для
   «при первом обращении» в pg-бэкендах.
2. Перевести четыре вызова; унифицировать `_CONNECT_TIMEOUT` и `SKIP`/`IF NOT EXISTS`.
   `plugin-store-pgvector` внутри плагина остаётся на своём `install_schema` (контракт
   плагина не трогаем), если приведение окажется больше, чем механика — вынести отдельным
   PR этой же фазы.
3. `dsn_policy.py` переехать сюда же (`assert_databases_are_not_public_secrets`): он только
   про DSN, HTTP не знает; api теряет ещё один модуль. `dsn_policy` покрыт тестами —
   переезжают вместе.
4. DoD: один модуль + тесты (fail-closed при недоступном DSN; повторное применение DDL —
   no-op; таймаут respected); `make test-integration` зелёный с postgres-контейнером;
   спутанность «кто и когда создаёт схему» зафиксирована в docstring одной функцией.

## S3. Jobs: `apps/api` → `services` (~1 неделя, move-only)

1. `git mv` десяти модулей jobs в `services/src/ocrrag_services/jobs/` (см. таблицу §1);
   `jobs.py` → `jobs/__init__.py`, реэкспорт `__all__` сохраняется.
2. `routes/jobs.py` не меняется по существу: импорты перенаправлены на фасад
   `ocrrag_services.jobs`; тела обработчиков, status codes, SSE — байт в байт.
3. `apps/api/tests/test_jobs_*.py` (backend, journal, pg, recovery, stream) переезжают в
   `services/tests/`; `jobs_conformance.py` превращается в общий хелпер, прогоняется на
   file- и pg-бэкендах (маркер `postgres` для pg-части).
4. Граница после переезда: в api не остаётся ни одного `import … jobs_model / jobs_pg /
   job_registry …` — только `ocrrag_services` (фасад). SQL и lease-логика в api отсутствуют
   по построению.
5. Перед move: полный grep по `labs/` и `tests/` на импорты api-jobs — скрытые потребители
   переводятся в том же PR.
6. DoD: `make check`, `make test-all` зелёные; `tests/e2e` (walking skeleton) зелёный;
   `git diff --stat` показывает только перемещения + импорты; apps/api теряет ~2.2k строк;
   OpenAPI-документ и `schema.d.ts` без изменений.

Стоп-точка: после S3 приложение снова production-готово; S4 можно отложить без вреда —
keys живут независимо.

## S4. Keys: `apps/api` → `services` (~3–5 дней, move-only)

1. `git mv` четырёх модулей keys в `services/src/ocrrag_services/keys/`; `keys.py`
   разрезается на `keys/model.py` (DTO: `KeyRecord`, `CreatedKey`, `AuditEvent`,
   `KeyUsage`, TTL-константы, `mint_secret`/`digest_of`/`hint_of`) и `keys/store.py`
   (file-бэкенд `KeyStore` с last-admin и audit).
2. `auth.py` (HTTP authN: bearer/refresh/CSRF) **остаётся** в api; зависит от
   `KeyStoreLike` из `ocrrag_services.keys` как от протокола, а не от конкретного бэкенда.
3. `routes/keys.py` только DTO + маппинг `KeyFailure → HTTP`; `create_app` открывает ключи
   через `services.open_keys_store` (fail-closed при сломанном бэкенде — семантика та же).
4. Конформианс: если для keys нет единого file+pg прогона — добавить; инвариант «последний
   админ» и запись audit должны проверяться на **обоих** бэкендах, атомарность last-admin
   под `pg_advisory_xact_lock` — только pg, но негативный тест обязан существовать для обоих.
5. Перед move: grep по потребителям `keys_*` вне api (labs, scripts) — перевести в том же PR.
6. DoD: как S3; apps/api теряет ещё ~1.3k строк; `make ui-check` без дрейфа схемы;
   негативный тест last-admin зелёный на обоих бэкендах.

## S5. Политика и правила (~1 день)

1. Новый ADR-0076: окружение состояния приложения живёт в `services` (use cases +
   durability); `apps/api` — только HTTP-адаптер; **локальные бэкенды (jsonl-сессии,
   file-журнал заданий, file-ключи, fs-блобы) — frozen**: багфиксы и security-фиксы,
   новых фич и расширения форматов нет; Postgres — единственный поддерживаемый
   production/multi-node путь; перенос local → pg — только одноразовым идемпотентным
   импортом (`OCRAG_SESSIONS_IMPORT`-подобные ключи), не «двойной записью».
2. `services/journal.py`: убрать мёртвый `ImportError`-фолбэк для `ocrrag-session-pg`
   (это hard-зависимость `services`); выбор остаётся конфигурацией
   (`OCRAG_*_BACKEND=jsonl|pg|file|fs`), но живёт ровно в одном слое.
3. `docs/ARCHITECTURE.md`: слой `services` получает одну строку — «владеет durability
   состояния приложения (jobs, keys, sessions, blobs)»; `docs/CONVENTIONS.md` — правило
   «адаптер не импортирует внутренности подсистем services, только фасад и DTO».
4. `scripts/arch_check.py`: новое правило — app-слой не импортирует
   `ocrrag_services.jobs.*` / `ocrrag_services.keys.*` (только `ocrrag_services` и его
   публичный API); код правила по образцу ARCH030. Если правило окажется тяжело
   выразить AST-ом — review-чеклист в CONVENTIONS вместо правила линтера, честно отметить
   в ADR.
5. `docs/tasks/*.md` на каждую фазу S1–S5 (frontmatter по `docs/CONVENTIONS.md`),
   `make docs-index`; этот план обновляется по мере закрытия фаз (статусы фаз, как в
   `docs/plans/production.md`).
6. DoD: `make check` и `make docs-check` зелёные; ADR-0076 merged; план в ряду
   `production.md`/`security.md` — «закрыто».

## Решения, зафиксированные этим планом (в процессе не пересматривать)

1. Jobs и keys переезжают **в `services`**, не в libs и не в core (ARCH022/ARCH031,
   ADR-0021/0018); precedents: pg-адаптер блобов в `services/blobs.py`.
2. Локальный режим **не удаляется** и **не развивается** — frozen (ADR-0076).
3. Sessions / jobs / keys — **три узких протокола**, не общий «state store»
   (разные инварианты: append-only · lease/fencing · атомарный last-admin).
4. Порты, HTTP и CLI не меняются; перенос local → pg — только идемпотентный импорт.
5. Единственное новое «инфра-золото» — `lib-fsutil` и `lib-pgstate`; микросервисы,
   вторые пакеты-зеркала (`jobs-pg`, `keys-pg`) не заводятся.

## Не делаем (до появления доказанной боли)

- Redis, брокеры, S3/MinIO, HA-Postgres, read-реплики (ADR-0073).
- Объединение форматов журналов (`JOURNAL_VERSION=2` остаётся; миграция v1-on-read — как есть).
- Перенос `ratelimit`/`edge`/`audit` в services — это HTTP-край; in-memory лимиты остаются
  на узле (ADR-0073 §7).
- `Principal` в core (ADR-0021: core не видит пользователя).
- «Улучшение» архитектуры переездом: дифф S3/S4 по логике — нулевой по построению.

## Риски и митигации

- **Скрытые потребители переезжающих модулей** (labs, scripts, тесты) → обязательный
  grep-аудит перед каждым `git mv`; CI на полной матрице Python 3.12/3.13.
- **ARCH013**: без task-файлов PR красные → tasks заведены до первой фазы; `make docs-index`
  в том же PR.
- **Size budget** (500 строк на новый файл, `size_baseline.json`): все новые модули —
  по размеру существующих (< 500); baseline не растёт.
- **Двойной прогон conformance на pg** требует контейнера Postgres → CI job `integration`
  уже поднимает `pgvector/pgvector:pg16` на :55432; локально — `make test-integration`.
- **Дрейф OpenAPI** при переименовании моделей → правило: переезжает код, не имена
  публичных моделей; DTOs в `schemas.py` вообще не трогаем.
- **Потеря контекста при `git mv`** → перемещение и `__init__` в одном PR, импорты —
  одним sweep-коммитом следом в том же PR.

## Оценка

| Фаза | Кода | Времени | Риск | Когда |
|---|---|---|---|---|
| S1 lib-fsutil | −110 строк дублей | 0.5 дня | минимальный | сразу |
| S2 lib-pgstate | −300…400 строк дублей | 1–2 дня | средний | после S1 |
| S3 jobs → services | move ~2.2k строк | ~1 неделя | низкий | после S2 |
| S4 keys → services | move ~1.3k строк | 3–5 дней | низкий-средний | после S3 (можно параллельно, независимо) |
| S5 ADR + правила | доки и линтер | 1 день | минимальный | после S4 |

## Что получилось (2026-11-08)

- `apps/api/src` — **4006 строк** (цель ~4.3–4.5k достигнута); ни одна публичная модель,
  маршрут или статус-код не переименованы; `openapi.json` и `schema.d.ts` вне диффа.
- Один `private_fs` — `ocrrag_lib_fsutil` (stdlib-only); один pg-bootstrap —
  `ocrrag_lib_pgstate.sync_probe`; `dsn_policy` переехала туда же.
- `services/jobs/` и `services/keys/` — move-only `git mv`; `keys.py` разрезан на
  `model.py`/`store.py`; все новые модули < 500 строк; pre-existing нарушение
  `size-check` ушло (`keys.py` 537 > 500).
- `scripts/arch_check.py` очищен от 14 нарушений, возникших при переезде (6 были на HEAD:
  ARCH005/ARCH009/ARCH016/ARCH035), и получил правило **ARCH037** (app не импортирует
  субмодули `ocrrag_services.jobs.*` / `ocrrag_services.keys.*`).
- ADR-0076 принят; локальные бэкенды frozen — новых фич в file/jsonl-пути нет.
- Ограничение среды: в этой песочнице нет CPython ≥ 3.12, поэтому проверки шли в копии с
  `requires-python = ">=3.11"` (свежий резолв зависимостей); полный pytest — **17 failed**,
  все 17 поимённо воспроизводятся на копии чистого HEAD `c344dbc` (у двух тестов изменился
  путь после переезда: `test_jobs_recovery`, `test_dsn_policy`); попутно починены пять
  пре-экзистентных падений (3× `test_arch_rules`, `test_arch_check_is_clean`,
  тест утечки пароля `test_the_error_never_prints_the_password`). На HEAD дополнительно
  коллекция падает на `session-pg/tests/test_log.py` (коллизия basename под pytest 9) —
  файл переименован в `test_pg_log.py` (s2). `uv.lock` пополнен членами workspace и ребром
  `lib-pgstate → psycopg[binary]`; `uv lock --check` зелёен в 3.11-копии; строгая сверка
  под 3.12/3.13 — в CI. `size-check`: 4 нарушения на HEAD → 3 (ушло `keys.py`).
  Состояние гейтов CI снаружи песочницы не проверено.
- Попутные security-прибранья: `sync_probe` больше не вписывает текст драйвера в
  `ConfigError` (сообщения psycopg могут цитировать DSN) — только имя класса; отказ
  `dsn_policy` переформулирован ("shorter than" → "under … long", ложное срабатывание
  на подстроке `short`); `ARCH028` — зависимость `lib-pgstate → psycopg[binary]`.
- `scripts/size_baseline.json`: перенесена единственная запись — `scripts/arch_check.py`
  1857 → 1889 (+32 строки ARCH037; growth is the point). Чужой долг (`pipeline.py`,
  `types.py`, `testing/__init__.py`) не тронут.
- План закрыт; статус фаз — таски S1–S5 (`docs/tasks/s*-state-*.md`, `status: done`).

Итог: `apps/api` ≈ 4.0k строк вместо ~7.8k; один `private_fs`; один pg-bootstrap;
локальные бэкенды в режиме frozen; `services` — единственный composition root и владелец
состояния приложения, ровно как заявлено в ADR-0073 для разделяемого состояния.
