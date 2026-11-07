# План: production для `ocrrag` — одна машина и несколько, без оверинжиниринга

- Статус: A выполнена (9/10; боевой смоук на docker-хосте ждёт); B1 и B2 написаны (код и
  conformance под маркером `postgres`), PG-прогон ждёт хост с Postgres; остальное не начато
- Основание: аудит кода на `23c3703` (схема хранения состояния, ADR-0018/0021/0033/0037)
- ADR решает: `docs/adr/0073-production-topology.md`
- Куда смотреть за целевым состоянием: `docs/multi-node.md`

## Статус

| Дорожка | Фаз | Готово | Осталось |
|---|---|---|---|
| A. Production на одной машине | 10 | 9 из 10 | боевой смоук на docker-хосте |
| B. Несколько машин (состояние в Postgres) | 6 | 4 из 6 + B6 частично | боевой смоук B1–B3; ingest-split/restart в B6 |
| C. Модели на отдельных машинах | 4 | 1 из 4 | пулы на GPU-хостах (инфра) |

Цель: довести `ocrrag` до состояния, где production — это `docker compose up` на любой
машине, а вторая машина появляется изменением env, а не переписыванием; стек при этом не
обрастает сервисами сверх Postgres, который уже обязателен.

Три дорожки независимы. A обязательна для любого production. C не зависит от A и B и не
меняет код вообще. B нужна только когда появится вторая машина или второй писатель;
внутри себя делится на шаги, после каждого из которых система снова production-готова.

## 0. Принципы

1. **Каждый этап оставляет систему рабочей.** Нет фазы, после которой production
   «временно недоступен»: compose и CLI существуют на каждом шаге.
2. **Ноль новых сервисов.** Всё разделяемое состояние — в Postgres (он и так есть).
   Если у шага появляется нужда в Redis/S3/брокере — шаг пересматривается, а не
   обрастает инфраструктурой.
3. **Оба режима всегда.** Локальный одноузловой режим — дефолт и часть CI
   (conformance на обоих бэкендах, e2e на обоих). Режим, который никто не запускает,
   считается отсутствующим.
4. **Один образ — все машины.** Различия между одной машиной и несколькими — только в
   env; образ и compose одни.
5. **Сначала упаковка, потом код.** Дорожка A не трогает логику приложения; код начинается
   с B1 (сессии), самого изолированного шага.

## A. Production на одной машине (1–4 дня, код приложения не меняется) — ВЫПОЛНЕНО

1. **A1. ADR и план.** ADR-0073 и этот документ (сделано).
2. **A2. Dockerfile.** Сделано: multi-stage от `python:3.12-slim`, `ghcr.io/astral-sh/uv:0.13.7`,
   `uv sync --frozen --no-dev --all-packages --no-editable` (entry points плагинов требуют
   установленных распределений — поэтому все пакеты, а не только `ocrrag-api`), непривилегированный
   пользователь `ocrrag`, `VOLUME /app/data`, `HEALTHCHECK` на `/healthz`, `CMD` —
   `ocrrag-api --spec /app/configs/pipeline/production.yaml --host 0.0.0.0 --port 8000`.
   Прод-OCR — `unlimited` (VLM llama-server); Paddle остаётся опциональной extra для локального
   запуска и в образ не входит (`uv sync --extra paddle` при необходимости). Образ в этом
   окружении не собирался (нет docker); сборку проверяет первый же `docker compose up --build`.
3. **A3. Корневой `docker-compose.yml`.** Сделано: `db` (pgvector/pgvector:pg17, published на
   `127.0.0.1:55432` для CLI на хосте, healthcheck, volume `pgdata`), `api` (loopback `:8000`,
   volume `ocrrag-data:/app/data`, read-only `configs/pipeline/production.yaml`), `web`
   (multi-stage `apps/web/Dockerfile`: node:22 build → nginx, static + прокси `/v1` и пробы
   на api; loopback `:8080`). Профиль `models` — четыре llama-server (embed/rerank/answerer/ocr)
   с volume `./data/models`; без профиля спеки указывают на внешний GPU-хост. `logging` —
   json-file с `max-size`/`max-file` у всех сервисов.
4. **A4. Схема и миграции.** Реализация отличается от первой редакции плана к лучшему для
   текущего кода: alembic не вводится — схема pgvector создаётся и дополняется самим плагином
   при `setup()` (`schema.install_schema`, `IF NOT EXISTS`, идемпотентно). Правило rolling
   deploy — только expand-изменения схемы; проверка на копии production-дампа (см.
   `docs/multi-node.md` → «Схема и миграции»). Alembic — отдельный ADR, когда понадобятся
   деструктивные миграции.
5. **A5. `.env.example`.** Сделано: `POSTGRES_*`, `OCRAG_AUTH=token`, `OCRAG_AUTH_TOKENS_FILE=/run/tokens.txt`.
   `docker-compose.yml` дополнительно выставляет `OCRAG_KEYS_FILE=/app/data/keys.json`.
   Прод-спека — `configs/pipeline/production.yaml.example` → `production.yaml` (gitignored),
   DSN и хосты моделей настраиваются там; env-интерполяции в спеках нет по дизайну (спека — данные).
6. **A6. Обратный прокси.** В репо — `apps/web/nginx.conf` (regex-прокси API-путей как в
   `vite.config.ts`, `client_max_body_size 66m`, `proxy_read_timeout 300s`, immutable-кэш
   `/assets/`). Внешний TLS-терминатор (nginx/Caddy) перед портами — по `docs/multi-node.md`;
   `limit_req` для глобального лимита — там же.
7. **A7. Бэкапы и restore.** Сделано: `scripts/backup.sh` (pg_dump -Fc + tar volume с
   исключением `cache/`, верификация архивов) и `scripts/restore.sh` (`--clean --if-exists`
   в pg + пересоздание data-каталогов); оба bash, с `set -euo pipefail`. Боевая проверка
   restore руками (квартальный drill) — на стороне оператора.
8. **A8. Пробы и логи.** `/healthz` — healthcheck образа; `/readyz` — алерт/LB. Логи — stdout →
   docker json-file с лимитами (задано для всех сервисов). `X-Request-ID` уже есть (ADR-0070).
   Замечание: пайплайн собирается без обращений к моделям, поэтому «ready» ≠ «модели доступны»:
   ingest/ask отдадут 503 (TransientError), пока модель недостижима, — это by design.
9. **A9. Порт uvicorn.** `--workers 1` зашит в `CMD` образа; горизонталь — только
   контейнерами/машинами.
10. **A10. Смоук и выпуск.** Чек-лист в `docs/multi-node.md` (bring-up, загрузка PDF,
    рестарт api, restore). Реальный прогон на docker-хосте не выполнялся в этом окружении —
    требуется `docker compose up -d --build` на машине с docker.

**Стоп-точка A.** Одна команда — production на любой машине; TLS, бэкапы, fail-closed auth.
Если вторая машина не нужна — дальше можно не идти никогда.

## B. Несколько машин (2–4 недели; код приложения)

Только после A. Внутри дорожки каждый шаг сам по себе оставляет систему рабочей.

1. **B1. Сессии → Postgres — написано, PG-прогон ждёт docker-хост.** Пакет
   `packages/session-pg` — зеркало API `ocrrag-session-jsonl`
   (`start/append/read/history/list/delete`) поверх протокола `SessionStore` и таблиц
   `sessions` + `session_events` (источник истины — события; `sessions` — проекция для
   листинга; обе пишутся в одной транзакции; писатели сериализуются `SELECT ... FOR UPDATE`,
   `seq` — `max(seq)+1`). DDL идемпотентен и применяется при первом обращении (ADR-0073 §10;
   Alembic не вводится). Выбор: `OCRAG_SESSIONS_BACKEND=jsonl|pg` (default `jsonl`),
   `OCRAG_SESSIONS_DSN` (default — loopback compose `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag`);
   имя `OCRAG_SESSIONS` не используется — оно занято CLI под путь к журналу. Services не
   меняют контракты (ADR-0009, ADR-0026): выбор бэкенда — фабрика `default_journal()` в
   `services/journal.py`, apps и use cases без изменений. Conformance-тесты
   `packages/session-pg/tests/` — под маркером `postgres` (в этой среде не запускались: нет
   Postgres); запуск: `docker compose up -d db` и `uv run pytest packages/session-pg`.
   Осталась одна строка риска — доказать `FOR UPDATE`-сериализацию под реальным параллельным
   ask (тест `test_concurrent_appends_keep_seq_unique` там же).
2. **B2. Ключи и аудит → Postgres — написано, PG-прогон ждёт docker-хост.** Живут в
   `apps/api` (`keys_pg.py` + `keys_pg_schema.py`; пакет не новый — KeyStore существует
   только там). Таблицы `keys` (digest UNIQUE, scopes jsonb, счётчики `usage_*` колонками)
   + `key_audit` (insert-only, `bigserial id` — канонический порядок чтения). «Последний
   админ не самоблокируется» переезжает в транзакции: каждая мутация — одна транзакция с
   `pg_advisory_xact_lock(hashtext('ocrrag:keys'))` + проверка живых админов внутри неё
   (гонка двух реплик: одна отказывает, вторая успешна; тест на это есть). Аудит пишется
   в той же транзакции, что и изменение ключа (сознательное отклонение от файлового
   «аудит — best effort»: неатомарный аудит недопустим для права управлять ключами).
   Write-then-rename не нужен: строка whole-or-absent. Счётчики — `UPDATE … x = x + 1` на
   запрос (5-секундный flush файла не нужен). Выбор: `OCRAG_KEYS_BACKEND=file|pg`
   (default `file`), `OCRAG_KEYS_DSN` (default — loopback compose), одноразовый
   идемпотентный импорт `OCRAG_KEYS_IMPORT=/path/keys.json` при старте (`ON CONFLICT
   (id) DO NOTHING`; digest/hint/счётчики/сроки переносятся; это миграция, не действие —
   audit-строк не пишется). Решение про флаг импорта — здесь, как и предписывал план.
   Контракты наружу не меняются; `KeyStoreLike` — единый async-протокол для обоих
   бэкендов (файловый KeyStore тоже стал async, bodies без изменений; исключение —
   синхронный 403-счётчик отказов через выделенное sync-соединение, т.к. litestar
   exception handlers синхронны). Тесты `apps/api/tests/test_keys_pg.py` — под маркером
   `postgres` (в этой среде не запускались: нет Postgres); запуск: `docker compose up -d db`
   и `uv run pytest apps/api -m postgres`. CI (integration job) их подхватит без изменений
   workflow.
3. **B3. Блобы. (Реализовано, as-built.)** Оба варианта:
   B3a — общий mount на `OCRAG_UPLOADS_ROOT` (ноль кода; `docs/multi-node.md`, секция
   «Блобы на нескольких узлах»);
   B3b — `BlobStorePg` (`services/src/ocrrag_services/blobs.py`): `bytea` ≤ 64 МиБ,
   адаптер к протоколу `BlobStorage` из `lib-storage`, ноль изменений use cases.
   Выбор конфигурацией: `OCRAG_BLOBS=fs|pg` (default `fs`) + `OCRAG_BLOBS_DSN`.
   Page-cache остаётся локальным в обоих вариантах. Идемпотентная схема (`blobs`),
   идемпотентный put (`ON CONFLICT (digest) DO NOTHING`), синхронный probe при
   выборе `pg` — недоступная БД останавливает сервис (fail closed, как keys.json).
   Conformance `check_blob_store` + целевые тесты — в `services/tests/test_blob_pg.py`
   под маркером `postgres` (в этой среде не запускались: нет Postgres); запуск:
   `docker compose up -d db` и `uv run pytest services -m postgres`. CI
   (integration job) их подхватит без изменений workflow.
4. **B4. Задания → Postgres.** (Реализовано, as-built.) Одна таблица `jobs` (`id`,
   `subject`, `state`, `retry_of`, `created_at`, `lease_until`, `lease_owner`,
   `payload jsonb`); `payload` — журнал v2 один-в-один, юниты и документы живут в нём.
   Отклонение от плана: отдельной таблицы `job_units` нет — захват на уровне задания
   (один узел — один воркер, ADR-0033), журнал заданий и так идёт в payload, поэтому
   второй формат и вторая таблица ничего не дают. Захват: `SELECT ... FOR UPDATE SKIP
   LOCKED` + lease 30 с, heartbeat писателя 5 с (заодно читает cancel-флаг); sweeper
   возвращает `queued` задания с истёкшим lease (crash recovery) и ставит точку после
   `MAX_ATTEMPTS`. Запись из воркера фенсится `lease_owner` — узел без lease строку не
   перезапишет. Отмена: монотонный флаг `cancel_requested` в payload +
   атомарная `mark_cancelled_if_queued`; кросс-узловая отмена — за один heartbeat.
   `MAX_PENDING_JOBS` — точный глобальный `count(*)` незавершённых (приём — вставка в
   транзакции с `pg_advisory_xact_lock`). Семантика ADR-0033/0037 один-в-один:
   `queued/running → queued` при старте после краша, `partial` как исход, повтор —
   новый job, `MAX_ATTEMPTS`. Выбор бэкенда: `OCRAG_JOBS_BACKEND=file|pg` (default
   `file`, как и до B4) + `OCRAG_JOBS_DSN`; `jobs_root` в pg-режиме игнорируется; в
   `file`-режиме всё как раньше. Одноразовая идемпотентная миграция — через
   `OCRAG_JOBS_IMPORT=<каталог>`. Старт с недоступной БД останавливает API (fail closed,
   как keys.json). Conformance `check_job_ledger` — общий контракт обеих реализаций
   (файловые тесты бегут без БД); `apps/api/tests/test_jobs_pg.py` под маркерами
   `integration`/`postgres` покрывает claim, фенсинг, sweeper, глобальный лимит,
   отмену и импорт против настоящего Postgres (локально проверено на встроенном
   PostgreSQL 16.2; в CI — integration job против compose-Postgres на 127.0.0.1:55432).
   Реестр-level двухузловой e2e осознанно не пишем (недетерминированность пробуждения
   claim-цикла); доказательство кластерных свойств — на уровне журнала.
5. **B5. Деплой и документы.** (Реализовано, as-built.) `compose.multi.yaml`
   (db + 2 реплики api без публикуемых портов + web edge; общий DSN из `.env`,
   `OCRAG_*_BACKEND=pg`, `OCRAG_BLOBS=pg`, общий `tokens.txt` ro-mount; рост —
   `docker compose -f compose.multi.yaml up -d --scale api=N`). `apps/web/nginx.conf`
   резолвит `api` через docker DNS на каждый запрос (round-robin по репликам).
   `docs/multi-node.md` переписан из спецификации в описание реальности: env-матрица
   (все `OCRAG_*`, с default), быстрый старт на N узлах, миграции (идемпотентный DDL на
   старте, rolling-safe; не-аддитивные — только одноразовый шаг под `pg_advisory_lock`),
   бэкапы (`pg_dump` покрывает всё, включая блобы в pg-режиме), ротация токенов и
   rolling restart по репликам, лимиты (per-node + LB `limit_req`; `MAX_PENDING_JOBS=32`
   — кластерный), troubleshooting («зависшие running» → истёкший lease → sweeper;
   разошедшиеся бэкенды между узлами → выровнять env). Шаг `docker compose config -q`
   в CI не добавлен: интеграционный токен не имеет `workflows`-права; валидацию держать
   в релизном чеклисте (см. docs/tasks/b5-deploy-docs.md).
6. **B6. Двухузловой e2e.** (Частично.) `apps/api/tests/test_schema_bootstrap.py`
   поднимает две реплики одновременно на пустой базе: общий bootstrap (keys, jobs,
   blobs, sessions, store) под advisory lock, ни одна не падает на `UniqueViolation`.
   Полный сценарий — ingest делится на claimed units без пересечений, сессия видна с
   обоих узлов, рестарт посреди ingest не дублирует OCR — остаётся ручным стендом:
   автоматизация claim-цикла недетерминирована (см. b4-jobs-pg), кластерные свойства
   доказаны тестами ledger.

**Стоп-точки B.** После B1+B2 — приложение stateless (история и права в БД): несколько
узлов уже безопасны для ask/search и админки. После B3 — безопасна загрузка файлов.
После B4 — безопасен параллельный ingest; до B4 мультиузел обслуживает только читающую
нагрузку.

## C. Модели на отдельных машинах (день в любой момент; кода нет)

1. **C1. Пул по ролям.** Один GPU-хост: llama-server embed (`:8098`), rerank (`:8090`),
   answerer (`:8091`), VLM-OCR (`:8099`) — или те роли, что используются. Сначала слоты
   `--parallel` в каждом сервере, второй экземпляр — когда упрётесь в vCPU/VRAM.
2. **C2. Балансировщик.** nginx `upstream` с `least_conn` + `max_fails=2 fail_timeout=30s`
   + `proxy_next_upstream` (примеры в `docs/multi-node.md`); spec указывает `base_url`
   на LB. HAProxy/Caddy/Traefik — тоже подойдут; клиент-сайд балансировки в приложении
   нет и не будет.
3. **C3. Идентичность моделей.** Копии роли — один и тот же GGUF/квант. Эмбеддинги:
   смена модели/`dim` = новый namespace = переиндексация (`stage_kinds.py`, `INDEX_PORTS`).
   Реранкер и ответчик — query-side, менять можно без переиндексации.
4. **C4. Размер пула.** Память: копия весов на экземпляр (Giga-Embeddings Q8_0 ≈ 0.5 ГБ,
   Qwen2.5-7B Q4 ≈ 4.7 ГБ + KV-кэш). Rerank — самый дешёвый кандидат на два узла (CPU
   ок, `ru-reranker-edge-150m`); answerer — самый дорогой, два узла = два GPU или
   много слотов.

## Не делаем (до появления доказанной боли)

- Redis и любые брокеры (очередь — `SKIP LOCKED` в Postgres; лимиты — `limit_req` на LB).
- S3/MinIO и общий object storage (до B3-предела: корпус заметно больше нескольких ГБ).
- Kubernetes/Swarm/Helm как требование; service mesh; auto-scaling; multi-region.
- HA-Postgres (реплика + failover / managed PG) — отдельный ADR, когда `pg_dump` перестанет
  устраивать как единственный инструмент аварийности.
- Prometheus/Grafana/OTEL — пока нет SLO; хватает проб, логов и `docker health`.
- Read-реплики Postgres для поиска; мультитенантность (ADR-0021, ADR-0022).
- Клиентский список бэкендов в плагинах — балансировка только на LB.
- Третий бэкенд любого хранилища «про запас».

## Решения, нужные до старта B

1. Production-OCR: **`unlimited`** (решено; Paddle остаётся опцией для локального запуска
   и отдельного образа, если понадобится).
2. Блобы: **оба варианта реализованы (B3a + B3b)** — `fs` остаётся дефолтом и
   рекомендуется при наличии общего mount; `OCRAG_BLOBS=pg` для деплоев N узлов без
   общего раздела (решение 2026-11). Переноса байт между режимами нет, выбор — на
   деплое (см. `docs/multi-node.md`).
3. Postgres: **самохостинг в compose** для старта; managed — отдельным решением, когда
   `pg_dump` перестанет устраивать как инструмент аварийности.
4. Web: **статика под nginx в compose** (`apps/web/Dockerfile` + `nginx.conf`) — сделано
   в A3; внешняя раздача возможна без изменений (тот же `dist/`).

## Оценка

| Дорожка | Кода | Инфры | Риски | Когда имеет смысл |
|---|---|---|---|---|
| A | 0 строк | Dockerfile, compose, nginx | низкие | всегда, первый шаг |
| C | 0 строк | GPU-хост(ы), nginx | низкие | когда модель не влезает/не успевает |
| B1–B3 | ~1.5–2k строк, встроенный DDL | общий mount или ничего | средние (сессии/права/блобы) | вторая машина для API |
| B3a | 0 строк | общий mount | низкие | есть NFS/EFS/общий раздел |
| B3b | ~300 строк | нет | низкие | нет общего mount |
| B4 | ~1.5–2k строк + миграции | нет | высокие (семантика ADR-0033/0037) | параллельный ingest |
