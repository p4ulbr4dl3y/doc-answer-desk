# Production и мультиузел: топологии, env, эксплуатация

- Статус: дорожка A **реализована** (`Dockerfile`, `docker-compose.yml`, `apps/web/Dockerfile`
  + `apps/web/nginx.conf`, `.env.example`, `configs/pipeline/production.yaml.example`,
  `scripts/backup.sh`, `scripts/restore.sh`). Дорожка B (общее состояние в Postgres) —
  ещё нет; разделы, помеченные «B», описывают целевое состояние по ADR-0073.
- Разделы «A» отражают текущее поведение кода (одноузловое приложение, упаковка);
  до выпуска B запуск на нескольких машинах API небезопасен (состояние локально).
- План и порядок работ: `docs/plans/production.md`; решения: `docs/adr/0073-production-topology.md`.

## Быстрый старт (A, одна машина)

```bash
cp .env.example .env            # задать POSTGRES_PASSWORD и, при необходимости, порты
openssl rand -hex 32 > tokens.txt
cp configs/pipeline/production.yaml.example configs/pipeline/production.yaml
docker compose up -d --build
curl -fsS localhost:8000/readyz   # {"status":"ready",...}
```

Web: `http://127.0.0.1:8080` (статика + прокси `/v1` на api). Для TLS поставьте nginx/
Caddy перед портами 8080/8000 — пример прокси ниже. GGUF-веса для `--profile models`
кладутся в `data/models/` (см. комментарии в `docker-compose.yml`).

## Топологии

### Одна машина (A, всегда поддерживается)

```
                 ┌───────────────────────────────┐
  :443 ── nginx ─┤  web (static, nginx)          │
                 ├───────────────────────────────┤
                 │  api  (uvicorn, workers=1)    │──► pgvector (compose, volume)
                 │  + llama-server embed/rerank  │──► llama-server (те же или другие хосты)
                 │  + answerer / VLM-OCR         │
                 └───────────────────────────────┘
```

CLI (`ocrrag ...`) при этом не знает про compose: он собирает пайплайн в процессе и
работает при лежащем сервере (`docs/CLI.md`).

### Несколько машин (B)

```
                 ┌──────────┐   ┌──────────┐
  :443 ── nginx ─┤  api #1  │   │  api #2  │ ...   (round-robin или least_conn, без affinity)
                 └────┬─────┘   └────┬─────┘
                      └───┬──────────┘
                    ┌─────▼──────┐      ┌─────────────────────────┐
                    │  Postgres  │      │ блобы: общий mount (B3a)│
                    │  (pgvector)│      │   или bytea в Postgres  │◄── режим B3b
                    └────────────┘      └─────────────────────────┘
                    llama-server-пулы: embed :8098, rerank :8090, answerer :8091,
                    VLM-OCR :8099 — по nginx upstream на каждую роль
```

Различия между топологиями — только env. Образ, compose и спеки пайплайна одни и те же.

## Матрица состояния: что где живёт

| Состояние | 1 машина (default) | N машин | Бэкап |
|---|---|---|---|
| Чанки, вектора, BM25 | Postgres (pgvector) | Postgres, тот же инстанс | `pg_dump` |
| Сессии/диалоги | JSONL `data/sessions/` | Postgres `sessions`, `session_events` (`OCRAG_SESSIONS_BACKEND=pg`) | с БД; JSONL — файлом |
| Задания ingest | журнал `data/jobs/*.json` | Postgres `jobs` (claim + lease; юниты в `payload`) | с БД |
| Ключи, аудит | `keys.json`, `audit.jsonl` | Postgres `keys`, `key_audit` (`OCRAG_KEYS_BACKEND=pg`) | с БД |
| Блобы загрузок | `data/uploads/` (FS) | B3a: общий mount; B3b: `bytea` в Postgres (`OCRAG_BLOBS=fs|pg`) | FS или БД соответственно |
| Page-cache растров | `data/cache/pages/` | то же, локально на каждом узле | не нужен (пересоздаётся) |
| Paddle / PDFium | in-process на узле | in-process на каждом узле | — |
| Модели (llama-server) | локально или на GPU-хосте | пулы за nginx (`least_conn`) | — |
| Токены auth | `OCRAG_AUTH_TOKENS_FILE` на узле | тот же файл на всех узлах (secret/конфиг-менеджмент) | в управлении секретами |
| Rate-limit buckets | память процесса | память × N узлов; глобальный лимит — `limit_req` на LB | — |

Page-cache никогда не разделяется: это чистый кэш, ключ — хеш источника.

## Env-переменные

Реализовано сейчас (этап A):

| Переменная | Default | Зачем |
|---|---|---|
| `OCRAG_AUTH` | `off` (loopback) | `token` — production (ADR-0021); в compose — `/run/tokens.txt` |
| `OCRAG_AUTH_TOKENS_FILE` | — | файл токенов (`openssl rand -hex 32 > tokens.txt`); читается один раз при старте |
| `OCRAG_KEYS_FILE` | `~/.local/share/ocrrag/keys.json` | файл ключей; в контейнере compose — `/app/data/keys.json` |
| `OCRAG_RATE_LIMIT_*` | см. `ratelimit.py` | бюджеты ask/ingest/read/admin в минуту; глобальный лимит — `limit_req` на LB |
| DSN стора | compose `db` | живёт в спеке: `store.config.dsn` в `configs/pipeline/production.yaml` |
| Хосты моделей | compose `embed`/`rerank`/`answerer`/`ocr` | в спеке (`base_url`); без models-профиля — внешний GPU-хост |
| `OCRAG_LAYOUTS_FILE` | `~/.local/share/ocrrag/layouts.json` | правки страниц (ADR-0044) |

Реализовано (этап B, as-built; код есть, PG-прогон — на docker-хосте):

| Переменная | Default | Зачем |
|---|---|---|
| `OCRAG_SESSIONS_BACKEND` | `jsonl` | `pg` — сессии в Postgres (обязателен на N узлах) |
| `OCRAG_SESSIONS_DSN` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | DSN сессий; в compose — `...@db:5432/ocrrag` |
| `OCRAG_KEYS_BACKEND` | `file` | `pg` — ключи и аудит в Postgres (обязателен на N узлах) |
| `OCRAG_KEYS_DSN` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | DSN ключей; в compose — `...@db:5432/ocrrag` |
| `OCRAG_KEYS_IMPORT` | — | одноразовый идемпотентный импорт существующего `keys.json` при старте |
| `OCRAG_BLOBS` | `fs` | `pg` — блобы `bytea` в Postgres; `fs` — общий mount (B3a). Page-кэш всегда локальный |
| `OCRAG_BLOBS_DSN` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | DSN блобов; в compose — `...@db:5432/ocrrag` |
| `OCRAG_UPLOADS_ROOT` | `data/uploads` | корень режима `fs`; на N узлах — общий mount |

Дальше по дорожке B (не реализовано):

| Переменная | Default | Зачем |
|---|---|---|
| Jobs в Postgres | — | `OCRAG_JOBS_BACKEND=pg` (default `file`) + `OCRAG_JOBS_DSN`; одноразовая идемпотентная миграция журнала `OCRAG_JOBS_IMPORT=<каталог>` |

Принцип на этапе B: один DSN (стора) по умолчанию, переопределение по роли при
необходимости; никаких новых обязательных сервисов.

## Блобы на нескольких узлах (B3)

Загрузка хранится как один блоб, адрес — SHA-256 содержимого: повторная загрузка тех же
байт — no-op, частичная запись никогда не видна (временный файл + `rename`). Значит, два
узла могут параллельно писать одно и то же место, и им не нужна координация — нужна только
общая находимость байт. Режим выбирается конфигом, не кодом (ADR-0073 §3):

- **`fs` (default, рекомендуется при возможности)** — `OCRAG_UPLOADS_ROOT` на общем
  разделе, смонтированном на всех узлах (общий раздел хоста, NFS/EFS, CSI shared PV).
  Ноль кода и ноль новых сервисов. Требования к mount: POSIX-имя файла и атомарный
  `rename` (NFS v3+ и локальные разделы подходят; объектные хранилища без атомарного
  rename — нет, блоб может оказаться оборванным). Права `0700`/`0600` выставляются
  самим стором, достаточно одного общего uid/gid или одинаковых числовых uid на узлах.
- **`pg` (для N узлов без общего раздела)** — `OCRAG_BLOBS=pg`, `OCRAG_BLOBS_DSN`
  (по умолчанию — loopback compose DSN, в compose ставьте `...@db:5432/ocrrag`).
  Таблица `blobs (digest text PK, bytes bytea NOT NULL, size_bytes bigint, created_at)`
  создаётся идемпотентно при старте и при первом обращении. Синхронный probe при
  выборе режима: недоступная БД останавливает сервис, как нечитаемый `keys.json` (B2).
  Байты уезжают в `pg_dump` автоматически (бэкап = один архив, restore без шага rsync),
  но база пухнет на размер корпуса — это осознанный trade-off режима, а не дефект.
  Предел 64 МиБ на блоб тот же, что у fs-стора (ADR-0033).
- **Page-кэш растров всегда локальный** (`data/cache/pages/`), не дублируйте и не делите:
  это кэш, ключ — хеш источника, пересоздаётся конвертором.

Переключение режима на живом деплое байты **не переносит**: режим выбирается на деплое.
`pg`-режим с существующим fs-корпусом отдаст `PermanentError «blob … is gone»` на старые
документы. Чтобы переехать, либо перенесите байты офлайн (выгрузка sha256 → `put` в новую
БД), либо переинициализируйтесь на пустой БД и перезаливайте источники; откат симметричен.

## Балансировка моделей (работает уже сегодня, код не меняется)

Приложение видит один `base_url` на стадию; пул — забота LB. Пример nginx
(`least_conn` — запросы переменной стоимости):

```nginx
upstream reranker {
    least_conn;
    server 192.168.1.11:8090 max_fails=2 fail_timeout=30s;
    server 192.168.1.12:8090 max_fails=2 fail_timeout=30s;
    keepalive 32;
}
server {
    listen 8090;
    location / {
        proxy_pass http://reranker;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_read_timeout 130s;   # больше timeout_s плагина (120 с)
        proxy_next_upstream error timeout http_502 http_503 http_504;
        proxy_next_upstream_tries 2;
    }
}
```

С HAProxy активные проверки: `option httpchk GET /health`. DNS round-robin без
health-check — не используется: мёртвый узел не выбрасывается из ротации.

Правила пула: копии роли — один GGUF/квант; `batch × 512 ≤ -ub` на сервере; эмбеддер
меняет namespace (переиндексация), реранкер и ответчик — нет. В спеке меняется одна
строка `base_url`, перезапуск процесса — и готово.

## Балансировка API (B)

```nginx
upstream ocrrag_api {
    least_conn;
    server 10.0.0.11:8000 max_fails=2 fail_timeout=15s;
    server 10.0.0.12:8000 max_fails=2 fail_timeout=15s;
}
server {
    listen 443 ssl;
    client_max_body_size 66m;      # 64 МиБ файла + multipart-запас (ADR-0033)
    proxy_read_timeout 300s;
    location / {
        proxy_pass http://ocrrag_api;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        limit_req zone=ocrrag burst=40 nodelay;   # глобальный лимит, общий на все узлы
    }
}
```

Affinity не нужна: сессии и задания — в Postgres. Пробы для LB и оркестратора:
`/healthz` (процесс жив) и `/readyz` (пайплайн собран и store отвечает, ≤ 2 с).

## Схема и миграции

Схема pgvector создаётся и дополняется самим плагином при `setup()` (`schema.install_schema`):
`CREATE ... IF NOT EXISTS`, идемпотентно, без внешнего инструмента. Отдельного шага
миграции на деплое **нет**; Alembic не вводится, пока изменения схемы аддитивны.

Правила для rolling deploy на нескольких узлах:

1. Только **expand-изменения**: новые колонки/таблицы/индексы; никаких DROP/RENAME в одном
   релизе с кодом, который на них завязан. Ломающее изменение — сначала релиз, где код
   индифферентен к обеим версиям схемы, уборка — следующим релизом.
2. DDL-локи Postgres сериализуют сам `install_schema`, так что конкурентный старт двух
   узлов после деплоя безопасен.
3. Перед деплоем со схемными изменениями: поднять копию production-дампа и проверить,
   что `install_schema` + чтение проходят (smoke: `ocrrag doctor` или `/readyz` = ready).
4. Откат — только к предыдущему образу; downgrade схемы не обещается. Если понадобятся
   деструктивные миграции — Alembic вводится отдельным ADR, а не тихо добавляется.

## Бэкапы и восстановление

В репо есть рабочие скрипты: `scripts/backup.sh [target-dir]` (pg_dump custom format +
tar volume с исключением `cache/`, самопроверка архивов) и `scripts/restore.sh <dump> <tgz>`
(`pg_restore --clean --if-exists` + пересоздание каталогов volume). Оба — bash,
идемпотентны только по факту «записали рядом новую копию»; restore — разрушительная
операция, перед ней остановите api (скрипт делает сам) и убедитесь, что дамп свежий.


| Что | Как | Период | Проверка восстановления |
|---|---|---|---|
| Postgres (чанки, сессии, jobs, keys) | `pg_dump -Fc | gzip > ocrrag-$(date +%F).dump.gz` | ежедневно, 14 дней хранения | раз в квартал: `createdb` из дампа + `/v1/readyz` = ready |
| Блобы `data/uploads/` (режим `fs`) | `rsync -a --delete` в другое место | ежедневно | выборочная сверка `sha256sum` vs `document_by_hash` |
| Блобы (режим `pg`) | покрыты бэкапом Postgres | ежедневно | вместе с БД |
| `keys.json`, токены, nginx-конфиг | в секрет-хранилище/конфиг-менеджменте | при изменении | — |
| Спеки `configs/pipeline/*.yaml` | git | — | — |

Восстановление на чистую машину: `git clone` → `.env` из секрет-хранилища →
`createdb` + `pg_restore` (или `psql < dump`) → поднять compose → `/v1/readyz` →
выборочный `/v1/search` по известному запросу → переключить DNS/LB.

## Ротация токенов (без просстоя)

1. Сгенерировать новые токены, дописать в `OCRAG_AUTH_TOKENS_FILE` (старые пока работают),
   задеплоить файл на все узлы.
2. Rolling restart узлов: один за другим, `readyz` зелёная → следующий.
   Каждый узел прочитывает файл на старте (ADR-0021).
3. Удалить старые токены, rolling restart ещё раз.

## Устранение типичных проблем

| Симптом | Вероятная причина | Действие |
|---|---|---|
| `/readyz` = 503 `{reason: pipeline}` | store или модель недоступны | логи `api`, `pg_isready`, проба llama-server `/health` |
| `/readyz` = 503 `{reason: timeout}` | store не отвечает ≤ 2 с | нагрузка на Postgres; `pg_stat_activity` |
| Задание висит в `running` после падения узла | узел умер с lease | подождать истечения lease → единица перезахватывается другим узлом автоматически (B4) |
| Документы не видны на втором узле | первый узел пишет в свой `data/uploads` (B3a не настроен) | общий mount или `OCRAG_BLOBS=pg` на обоих узлах |
| Загрузки/скачивания 503, `/readyz` зелёная в режиме `pg` | `OCRAG_BLOBS`/`OCRAG_BLOBS_DSN` различаются между узлами или БД недоступна с этого узла | выровнять env на всех узлах; `OCRAG_BLOBS=fs` как аварийный откат (байты, уже записанные в `pg`, при этом не видны) |
| Сессии «пропадают» при переходе на другой узел | `OCRAG_SESSIONS_BACKEND` не `pg` на одном из узлов | выровнять env на всех узлах |
| Права разводятся между узлами / ключ отозван только на одном | `OCRAG_KEYS_BACKEND` не `pg` на одном из узлов | выровнять env на всех узлах |
| После переезда на `pg` старые ключи «исчезли» | импорт `keys.json` не выполнялся | `OCRAG_KEYS_IMPORT=/путь/keys.json` → рестарт → убрать флаг (импорт идемпотентен) |
| Апстрим отдаёт 502 на rerank/embed | мёртвый экземпляр модели | `docker ps` на модельных хостах, `proxy_next_upstream` уже шлёт на живой |
| ingest/ask → 503 (TransientError) при живом `/readyz` | модель недостижима (embed/rerank/answerer/OCR); пайплайн собирается без моделей | проверить `base_url` в спеке и `/health` модели; `docker compose logs api` |
| 502 от `web` после обновления api | nginx закэшировал IP api при старте | `docker compose restart web` (в `up -d` порядок web после api, но IP api меняется при пересоздании) |
| `429 JobQueueFull` под нагрузкой | глобальный лимит незавершённых (32) | дождаться дренажа или поднять `MAX_PENDING_JOBS` осознанно |
| 403 `paths` на токене | `paths`-ингест локальный по дизайну (ADR-0033) | грузить через `POST /v1/documents` |

## Чек-лист выпуска на N машин

1. B1–B4 выпущены (или соответствующий этап A/C только), `make check` зелёный.
2. `pg_dump` свежее 24 часов; restore проверен хотя бы один раз на этом стенде.
3. `OCRAG_SESSIONS_BACKEND=pg`/`OCRAG_SESSIONS_DSN`, `OCRAG_KEYS_BACKEND=pg`/`OCRAG_KEYS_DSN` и `OCRAG_BLOBS`/`OCRAG_BLOBS_DSN` (или общий mount на `OCRAG_UPLOADS_ROOT`) одинаковы на всех узлах; `.env` не в git.
4. Схема применяется самим api при старте (идемпотентный DDL); на копии production-дампа проверены `install_schema` и `/readyz`.
5. nginx: `/healthz`/`/readyz` прописаны как пробы LB; `limit_req` включён.
6. Прогон: загрузка PDF → `202` → `done`; `/v1/ask` с цитатой; сессия видна с обоих узлов;
   рестарт одного узла посреди ingest не роняет второй.
7. Ротация токенов отрепетирована один раз до первого инцидента.
