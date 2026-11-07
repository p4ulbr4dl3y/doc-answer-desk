# Production и мультиузел: топологии, env, эксплуатация

- Статус: дорожки **A и B реализованы и влиты** (A — упаковка: `Dockerfile`,
  `docker-compose.yml`, `apps/web/`, web-edge с per-request DNS; B — общее состояние в
  Postgres: B1 сессии, B2 ключи/аудит, B3 блобы, B4 очередь заданий; мультиузел —
  `compose.multi.yaml`). Дальше по плану — B6 (двухузловой e2e); дорожка C (модели на
  отдельных машинах) кода не требует и не имеет.
- Env-матрица, бэкапы, ротация токенов и troubleshooting ниже описывают **то, что уже
  работает**, а не целевое состояние. Расхождения — пожалуйста, репортите как баги.
- План и порядок работ: `docs/plans/production.md`; решения: `docs/adr/0073-production-topology.md`.

## Быстрый старт (одна машина)

```bash
cp .env.example .env
openssl rand -hex 24            # -> POSTGRES_PASSWORD в .env (дефолт `ocrrag` API не примет)
openssl rand -hex 32 > tokens.txt
cp configs/pipeline/production.yaml.example configs/pipeline/production.yaml
# спека — данные, env не интерполирует: пароль БД вписывается в DSN стора буквально
docker compose up -d --build
curl -fsS localhost:8000/readyz   # {"status":"ready"}
```

Web: `http://127.0.0.1:8080` (статика + прокси API на тот же origin). Для TLS-профиля
задайте `OCRAG_SITE_ADDRESS` и включите `docker compose --profile tls up -d`; профиль
выключен по умолчанию. Для реального домена выставьте `OCRAG_TLS_BIND=0.0.0.0`, откройте
80/443 снаружи и направьте DNS на хост; локальный `localhost` профиль — только smoke-test.
GGUF-веса для `--profile models` кладутся в `data/models/`.

## Быстрый старт (несколько узлов на одной машине — compose.multi.yaml)

```bash
cp .env.example .env            # POSTGRES_PASSWORD — один и тот же во всех местах
openssl rand -hex 32 > tokens.txt   # тот же файл будет на всех репликах (ro-mount)
cp configs/pipeline/production.yaml.example configs/pipeline/production.yaml
# тот же пароль в DSN стора, что и в .env: реплики читают одну базу
docker compose -f compose.multi.yaml up -d --build
curl -fsS localhost:8080/v1/readyz   # {"status":"ready",...}
docker compose -f compose.multi.yaml ps   # db + api ×2 (replicas) + web
docker compose -f compose.multi.yaml up -d --scale api=3   # рост — одной командой
```

Реплики `api` stateless: sessions, keys/audit, блобы и очередь заданий — в Postgres
(`OCRAG_*_BACKEND=pg`, `OCRAG_BLOBS=pg`), порты наружу не публикуют, edge — `web`
(одинаковый `tokens.txt` всем репликам — читается один раз на старте, ADR-0021). DSN
стора в `production.yaml` указывает на `db:5432`; пароль в спеке — тот же
`POSTGRES_PASSWORD` из `.env` (спека не интерполирует env, значение вписывается буквально).
API, который слушает не loopback, отказывается стартовать с паролем из примеров —
`ocrrag` в `.env`, в `OCRAG_*_DSN` или в спеке (ADR-0074 §2); исключение —
`OCRAG_ALLOW_INSECURE_DB_PASSWORD=1` для dev-стенда.

На несколько **физических машин**: та же сборка образа, общий `tokens.txt`, DSN любого
бэкенда переопределяется через `OCRAG_*_DSN` (например, на внешний managed Postgres),
три реплики на разных хостах за одним LB — см. «Балансировка API». Спека `production.yaml`
и env обязаны совпадать между узлами (модель, namespace, бэкенды).

## TLS, доверенные прокси и заголовки края

Одноузловой стек имеет необязательный Caddy с авто-HTTPS: `OCRAG_SITE_ADDRESS=example.org`
и `docker compose --profile tls up -d`. Для публичного ACME challenge нужны DNS на этот
хост, входящие 80/443 и `OCRAG_TLS_BIND=0.0.0.0`; по умолчанию bind остаётся loopback.
Caddy хранит сертификаты в `caddy-data`, проксирует на `web`, а HSTS выдаёт только на
HTTPS. Этот профиль не активируется обычным `docker compose up` и не проверяется Docker
smoke-тестом в CI. Для локальной проверки допустим `localhost` и `curl -k`.

`OCRAG_TRUSTED_PROXIES` — список IP/CIDR прокси, которые подключаются прямо к API; без
него token-режим на non-loopback bind отказывает стартом. Compose приводит значения для
loopback и частных bridge-сетей лишь как удобный локальный default. Nginx отдельно
доверяет real-IP headers только isolated `edge-backend` сети `172.31.240.0/24`, где
находятся Caddy и web (`web-edge` alias гарантирует маршрут через этот сегмент); при изменении её subnet синхронно обновите `set_real_ip_from` в
`apps/web/nginx.conf`. Вне этого стека замените proxy CIDR на фактические сети:
чрезмерно широкая доверенная сеть позволяет соседу подделать forwarded headers. API идёт
по `X-Forwarded-For` справа налево до первого
неназванного адреса и принимает `X-Forwarded-Proto` только от доверенного peer. На прямом
недоверенном подключении оба заголовка игнорируются; частный неназванный peer вызывает
одно предупреждение в логе.

Nginx на `web` отдаёт CSP с SHA-256 хешем единственного bootstrap-скрипта из
`apps/web/index.html`, `frame-ancestors 'none'`, `X-Frame-Options`, `nosniff`,
`no-referrer` и `Permissions-Policy`. Узкая директива `style-src-attr 'unsafe-inline'`
нужна динамическим React layout-стилям; `script-src` остаётся без `unsafe-inline`, а
inline `<style>`-блоки разрешены только с того же origin. Изменение inline-скрипта
требует обновить CSP hash;
`tests/security/test_edge_headers.py` сверяет фактические байты. HSTS намеренно отсутствует
на HTTP и устанавливается Caddy в TLS-профиле. Край ограничивает API до 25 запросов/с с
burst 50, POST — дополнительными 5/с с burst 10, а долгие соединения — 64 на IP; отказ по
частоте — 429. Эти лимиты являются пер-IP защитой одного edge, не глобальным кластерным
бюджетом.

Модельные llama-server не публикуют порты и изолированы отдельной `internal`-сетью вместе
с API. Для `--profile models` замените placeholder `OCRAG_MODELS_API_KEY` и впишите то же
значение в `api_key` четырёх model stages в `production.yaml`: pipeline spec не
интерполирует переменные среды. Не запускайте профиль с placeholder-ключом. Внешнему
провайдеру моделей обязателен TLS; передача корпуса за периметр требует отдельного
согласования обработки данных.

## Топологии

### Одна машина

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

### Несколько узлов

```
                 ┌──────────┐   ┌──────────┐
  web :8080 ─────┤  api #1  │   │  api #2  │ ...   (per-request DNS round-robin, без affinity)
                 └────┬─────┘   └────┬─────┘
                      └───┬──────────┘
                    ┌─────▼──────┐      ┌─────────────────────────┐
                    │  Postgres  │      │ блобы: общий mount (B3a)│
                    │  (pgvector)│      │   или bytea в Postgres  │◄── режим B3b (default)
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
| Блобы загрузок | `data/uploads/` (FS) | B3a: общий mount; B3b: `bytea` в Postgres (`OCRAG_BLOBS=fs\|pg`) | FS или БД соответственно |
| Page-cache растров | `data/cache/pages/` | то же, локально на каждом узле | не нужен (пересоздаётся) |
| Paddle / PDFium | in-process на узле | in-process на каждом узле | — |
| Модели (llama-server) | локально или на GPU-хосте | пулы за nginx (`least_conn`) | — |
| Токены auth | `OCRAG_AUTH_TOKENS_FILE` на узле | тот же файл на всех узлах (secret/конфиг-менеджмент) | в управлении секретами |
| Rate-limit buckets | память процесса | память × N узлов; глобальный лимит — `limit_req` на LB | — |

Page-cache никогда не разделяется: это чистый кэш, ключ — хеш источника.

## Env-переменные

Реализовано (всё, что ниже — исполняемый код):

| Переменная | Default | Зачем |
|---|---|---|
| `OCRAG_AUTH` | `off` (loopback) | `token` — production (ADR-0021); в compose — `/run/tokens.txt` |
| `OCRAG_AUTH_TOKENS_FILE` | — | файл токенов (`<token>` или `<token> expires=<RFC3339> scopes=<csv>`); читается один раз при старте |
| `OCRAG_KEYS_FILE` | `~/.local/share/ocrrag/keys.json` | файл ключей; в контейнере compose — `/app/data/keys.json` |
| `OCRAG_LAYOUTS_FILE` | `~/.local/share/ocrrag/layouts.json` | правки страниц (ADR-0044) |
| `OCRAG_RATE_LIMIT_*` | см. `ratelimit.py` | бюджеты ask/ingest/read/admin в минуту; глобальный лимит — `limit_req` на LB |
| `OCRAG_TRUSTED_PROXIES` | loopback + private CIDRs в compose | доверенные IP/CIDR непосредственных прокси; заголовки от остальных игнорируются |
| `OCRAG_SITE_ADDRESS` | `localhost` | домен Caddy при включённом `tls`-профиле |
| `OCRAG_TLS_BIND` | `127.0.0.1` | адрес хоста для публикации портов 80/443 Caddy |
| `OCRAG_MODELS_API_KEY` | примерный placeholder | ключ команд llama-server; такой же случайный ключ нужно вписать в четыре `api_key` в спеки |
| DSN стора | compose `db` | живёт в спеке: `store.config.dsn` в `configs/pipeline/production.yaml` |
| Хосты моделей | compose `embed`/`rerank`/`answerer`/`ocr` | в спеке (`base_url`); без models-профиля — внешний GPU-хост |
| `OCRAG_SESSIONS_BACKEND` | `jsonl` | `pg` — сессии в Postgres (обязателен на N узлах) |
| `OCRAG_SESSIONS_DSN` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | DSN сессий; в compose — `...@db:5432/ocrrag` |
| `OCRAG_KEYS_BACKEND` | `file` | `pg` — ключи и аудит в Postgres (обязателен на N узлах) |
| `OCRAG_KEYS_DSN` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | DSN ключей; в compose — `...@db:5432/ocrrag` |
| `OCRAG_KEYS_IMPORT` | — | одноразовый идемпотентный импорт `keys.json` при старте |
| `OCRAG_KEYS_MAX_TTL_DAYS` | `365` | максимальный срок нового ключа и продления; ключ без даты создаётся на 90 дней (или на меньший заданный максимум) |
| `OCRAG_BLOBS` | `fs` | `pg` — блобы `bytea` в Postgres; `fs` — общий mount (B3a). Page-кэш всегда локальный |
| `OCRAG_BLOBS_DSN` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | DSN блобов; в compose — `...@db:5432/ocrrag` |
| `OCRAG_UPLOADS_ROOT` | `data/uploads` | корень режима `fs`; на N узлах — общий mount |
| `OCRAG_JOBS_BACKEND` | `file` | `pg` — очередь заданий в Postgres (обязателен на N узлах) |
| `OCRAG_JOBS_DSN` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | DSN заданий; в compose — `...@db:5432/ocrrag` |
| `OCRAG_JOBS_IMPORT` | — | одноразовый идемпотентный импорт файлового журнала (`data/jobs`) в таблицу `jobs` при старте |

Принцип: один DSN (стора) по умолчанию, переопределение по роли при необходимости;
никаких новых обязательных сервисов. **Все бэкенды на всех репликах обязаны быть
одинаковыми** — раздельный выбор (file на одном узле, pg на другом) раздваивает состояние
молча (см. troubleshooting).

## Задания в Postgres (B4): что видит оператор

`OCRAG_JOBS_BACKEND=pg` превращает очередь в общую: любой узел берёт любое задание.
Захват — `SELECT ... FOR UPDATE SKIP LOCKED` под транзакцией, `attempts += 1`, lease 30 с;
писатель heartbeat'ит строку каждые 5 с (заодно читает флаг отмены). Узел, потерявший
lease (падение, зависание > 30 с), больше не может записать строку — она вернулась в
`queued` к тому моменту, когда sweeper это заметит, и её заберёт другой узел; юнит в
работе становится `pending` и выполняется заново идемпотентно. Повторённое задание —
новый job (`retry_of`), как и раньше. `MAX_PENDING_JOBS` (32) считается **на весь
кластер** под advisory lock: 33-е незавершённое задание получает `429 JobQueueFull`
независимо от того, на какой узел попало. Отмена (в т.ч. с другого узла) видна писателю
на ближайшем heartbeat (≤ 5 с). После `MAX_ATTEMPTS` (3) sweeper ставит точку: задание
честно `failed` с сохранёнными выполненными юнитами.

Миграция с файлового журнала: остановите api → `OCRAG_JOBS_IMPORT=/app/data/jobs` →
старт api (незавершённые задания вернутся в `queued`, как после краша) → убедитесь,
что идёт штатная работа → уберите флаг. Импорт идемпотентен (`ON CONFLICT DO NOTHING`).

## Блобы на нескольких узлах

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
  (в compose ставьте `...@db:5432/ocrrag`). Таблица `blobs (digest text PK, bytes bytea
  NOT NULL, size_bytes bigint, created_at)` создаётся идемпотентно при старте.
  Синхронный probe: недоступная БД останавливает сервис, как нечитаемый `keys.json`.
  Байты уезжают в `pg_dump` автоматически, но база пухнет на размер корпуса — осознанный
  trade-off режима. Предел 64 МиБ на блоб тот же, что у fs-стора (ADR-0033).
- **Page-кэш растров всегда локальный** (`data/cache/pages/`), не дублируйте и не делите:
  это кэш, ключ — хеш источника, пересоздаётся конвертором.

Переключение режима на живом деплое байты **не переносит**: режим выбирается на деплое.
`pg`-режим с существующим fs-корпусом отдаст `PermanentError «blob … is gone»` на старые
документы. Чтобы переехать, либо перенесите байты офлайн (выгрузка sha256 → `put` в новую
БД), либо переинициализируйтесь на пустой БД и перезаливайте источники; откат симметричен.

## Балансировка моделей (работает, код не меняется)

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

## Балансировка API

В `compose.multi.yaml` реплики `api` наружу не публикуются; edge — `web`, чей nginx
резолвит `api` через docker DNS **на каждый запрос** (`resolver 127.0.0.11 valid=10s` +
переменная в `proxy_pass`), поэтому round-robin по живым репликам работает сразу после
`up`, без перезапуска nginx при пересоздании контейнеров. На несколько машин — внешний
LB с health-check на `/readyz`, least_conn, без affinity (состояние в Postgres):

```nginx
upstream ocrrag_api {
    least_conn;
    server api1.internal:8000 max_fails=2 fail_timeout=15s;
    server api2.internal:8000 max_fails=2 fail_timeout=15s;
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

Пробы для LB и оркестратора: `/healthz` (процесс жив) и `/readyz` (пайплайн собран и
store отвечает, ≤ 2 с).

## Схема и миграции

Схема pgvector создаётся и дополняется самим плагином при `setup()`; `sessions`,
`keys`/`key_audit`, `jobs`, `blobs` — при старте и первом обращении
(`CREATE ... IF NOT EXISTS`). **Отдельного шага миграции на деплое нет.** Голый
`IF NOT EXISTS` не спасает от гонки: две реплики проходят проверку каталога и одна
падает на `UniqueViolation` (`pg_type_typname_nsp_index`) — это ловилось на холодном
`up` compose с двумя репликами. Поэтому все pg-бэкенды берут
`pg_advisory_xact_lock(hashtext('ocrrag:schema'))` на время DDL: вторая реплика ждёт
commit первой и видит готовые таблицы. Лок живёт только bootstrap, запросы он не
сериализует. Регрессия — `apps/api/tests/test_schema_bootstrap.py`.

Правила для rolling deploy:

1. Только **expand-изменения**: новые колонки/таблицы/индексы; никаких DROP/RENAME в одном
   релизе с кодом, который на них завязан. Ломающее изменение — сначала релиз, где код
   индифферентен к обеим версиям схемы, уборка — следующим релизом.
2. Перед деплоем со схемными изменениями: поднять копию production-дампа и проверить,
   что старт + `readyz` проходят.
3. Если когда-нибудь появится не-аддитивная миграция — только отдельным одноразовым
   шагом под `pg_advisory_lock` до rolling restart (пример):

   ```sh
   psql "$DSN" <<'SQL'
   SELECT pg_advisory_lock(hashtext('ocrrag:migrate'));
   -- ALTER TABLE ... ;
   SELECT pg_advisory_unlock(hashtext('ocrrag:migrate'));
   SQL
   ```

   и только после него — выкатка кода. Alembic вводится отдельным ADR, а не тихо.
4. Откат — только к предыдущему образу; downgrade схемы не обещается.

## Бэкапы и восстановление

В репо есть рабочие скрипты: `scripts/backup.sh [target-dir]` (pg_dump custom format +
tar volume с исключением `cache/`, самопроверка архивов) и `scripts/restore.sh <dump> <tgz>`
(`pg_restore --clean --if-exists` + пересоздание каталогов volume). Оба — bash,
идемпотентны только по факту «записали рядом новую копию»; restore — разрушительная
операция, перед ней остановите api и убедитесь, что дамп свежий.

| Что | Как | Период | Проверка восстановления |
|---|---|---|---|
| Postgres целиком (чанки, сессии, jobs, keys, блобы в режиме `pg`) | `pg_dump -Fc > ocrrag-$(date +%F).dump` | ежедневно, 14 дней хранения | раз в квартал: `createdb` из дампа + `/v1/readyz` = ready |
| Блобы `data/uploads/` (режим `fs`) | `rsync -a --delete` в другое место | ежедневно | выборочная сверка `sha256sum` vs `document_by_hash` |
| `keys.json`, токены, nginx-конфиг | в секрет-хранилище/конфиг-менеджменте | при изменении | — |
| Спеки `configs/pipeline/*.yaml` | git | — | — |

Восстановление на чистую машину: `git clone` → `.env` из секрет-хранилища →
`createdb` + `pg_restore` → поднять compose → `readyz` → выборочный `/v1/search` по
известному запросу → переключить DNS/LB. Блобы в `pg` восстанавливаются вместе с базой,
без отдельного шага.

## Rolling restart и ротация токенов (без простоя)

Один и тот же процедура для апгрейда образа и для ротации `tokens.txt`:

1. Если ротируете токены: сгенерировать новые, дописать в файл (старые пока работают),
   раздать файл на все узлы.
2. Rolling restart:
   - на одной машине (compose.multi.yaml): `docker compose -f compose.multi.yaml up -d
     --scale api=1` (осталось одна реплика, задраинить через LB/health-check), дождаться
     `readyz`, затем `--scale api=2` — пересоздаёт по одной; для апгрейда образа то же
     с `--build`.
   - на нескольких машинах: машина за машиной — вывести узел из LB (health-check),
     `systemctl restart ocrrag-api` (или рестарт контейнера), дождаться `readyz` → следующий.
   Порядок: LB не форвардит на выключенную реплику, ingest продолжают остальные; задания
   in-flight дождутся терминального состояния либо их заберёт другая реплика после lease.
3. Удалить старые токены, rolling restart ещё раз.

Каждый узел прочитывает `tokens.txt` один раз на старте (ADR-0021) — поэтому и rolling.

## Лимиты

| Что | Где | Значение |
|---|---|---|
| Rate limit (ask/ingest/read/admin) | в процессе, на узел | `OCRAG_RATE_LIMIT_*`; общий на кластер счётчик не вводится by design |
| Лимиты края | nginx web | 25 req/s + burst 50, POST 5 req/s + burst 10, 64 соединения/IP; 429 при превышении |
| Глобальный лимит запросов | внешний LB | `limit_req` в nginx (пример выше); compose edge ограничивает каждый IP локально |
| Незавершённые задания | Postgres, кластер | `MAX_PENDING_JOBS=32` (ADR-0033); сверх — `429 JobQueueFull` |
| Попытки ingest | задание | `MAX_ATTEMPTS=3` → честный `failed`, выполненные юниты сохранены |

## Устранение типичных проблем

| Симптом | Вероятная причина | Действие |
|---|---|---|
| `/readyz` = 503 `{reason: pipeline}` / store | store или модель недоступны | логи `api`, `pg_isready`, проба llama-server `/health` |
| `/readyz` = 503 `{reason: timeout}` | store не отвечает ≤ 2 с | нагрузка на Postgres; `pg_stat_activity` |
| Узлы «видят разное» (задания, сессии, ключи) | бэкенды разошлись между репликами (file на одном, pg на другом) | выровнять `OCRAG_*_BACKEND` на ВСЕХ узлах → rolling restart |
| Задание висит в `running` после падения узла | узел умер с lease | подождать ≤ 30 с (lease) — sweeper вернёт его в `queued`, другой узел возьмёт |
| Юнит выполняется повторно | это by design (идемпотентность) после requeue | мониторить thrash: частые requeue = падающая OCR-стадия |
| Задание в `queued`, никто не берёт | все реплики на `file`-бэкенде, либо `api` не видит Postgres | логи api; `SELECT state, count(*) FROM jobs GROUP BY 1`; выровнять `OCRAG_JOBS_BACKEND=pg` |
| Повторный импорт журнала | безопасно: `OCRAG_JOBS_IMPORT` идемпотентен | снять флаг после первого успешного старта |
| Документы не видны на втором узле | первый узел пишет в свой `data/uploads` (B3a не настроен, blobs fs без mount) | общий mount или `OCRAG_BLOBS=pg` на всех узлах |
| Загрузки/скачивания 503, `/readyz` зелёная в режиме `pg` | `OCRAG_BLOBS`/`OCRAG_BLOBS_DSN` различаются между узлами или БД недоступна с этого узла | выровнять env на всех узлах; `OCRAG_BLOBS=fs` как аварийный откат (байты уже записанные в `pg`, при этом не видны) |
| Сессии «пропадают» при переходе на другой узел | `OCRAG_SESSIONS_BACKEND` не `pg` на одном из узлов | выровнять env на всех узлах |
| Права разводятся между узлами / ключ отозван только на одном | `OCRAG_KEYS_BACKEND` не `pg` на одном из узлов | выровнять env на всех узлах |
| После переезда на `pg` старые ключи «исчезли» | импорт `keys.json` не выполнялся | `OCRAG_KEYS_IMPORT=/путь/keys.json` → рестарт → убрать флаг (импорт идемпотентен) |
| Web проксирует только на одну реплику | старая сборка web (upstream резолвился один раз) | обновить образ web: в `apps/web/nginx.conf` теперь per-request DNS |
| 502 от `web` после обновления api | web смотрит на несуществующий контейнер до ресоздания api | `docker compose restart web` (порядок в `up -d`, но IP api меняется при пересоздании) |
| Апстрим отдаёт 502 на rerank/embed | мёртвый экземпляр модели | `docker ps` на модельных хостах, `proxy_next_upstream` уже шлёт на живой |
| ingest/ask → 503 (TransientError) при живом `/readyz` | модель недостижима (embed/rerank/answerer/OCR); пайплайн собирается без моделей | проверить `base_url` в спеке и `/health` модели; `docker compose logs api` |
| `429 JobQueueFull` под нагрузкой | глобальный лимит незавершённых (32) | дождаться дренажа или осознанно поднять `MAX_PENDING_JOBS` |
| API отказывает стартовать с `OCRAG_TRUSTED_PROXIES` | token mode на non-loopback без списка доверия | назвать сети непосредственного proxy/LB; не задавать `0.0.0.0/0` |
| клиентский IP всегда равен адресу прокси | proxy peer отсутствует в `OCRAG_TRUSTED_PROXIES` | добавить точный peer CIDR и проверить `X-Forwarded-For` |
| Caddy не выпускает сертификат | DNS/ports/bind не доступны из Интернета | проверить A/AAAA, 80/443 и `OCRAG_TLS_BIND=0.0.0.0`; `localhost` не для публичного TLS |
| модель отвечает 401 или API получает 401 от модели | ключи в env и pipeline spec расходятся | синхронно заменить `OCRAG_MODELS_API_KEY` и четыре `api_key` значения |
| 403 `paths` на токене | `paths`-ингест локальный по дизайну (ADR-0033) | грузить через `POST /v1/documents` |

## Ограничения (честно)

- B6 закрыт частично: интеграционный тест поднимает две реплики одновременно на
  пустой базе и проверяет общий bootstrap (ключи, jobs, blobs, sessions, store).
  Сквозной ingest с разделением юнитов и рестартом узла посреди OCR автоматического
  теста не имеет: это ручной стенд, кластерные свойства журнала доказаны тестами
  уровня ledger (PR #11).
- Rate limit на узел, а не кластерный (общего счётчика нет by design, ADR-0073 §7).
- Page-cache и PDFium/paddle — локальны на каждом узле; горячий старт после деплоя
  медленнее.
- Реплики обязаны отдавать одну и ту же модель (эмбеддер входит в `INDEX_PORTS`).
- Обычный compose публикует web/API только на loopback; Caddy `tls` profile opt-in и по
  умолчанию тоже привязывает 80/443 к loopback. Публичный TLS требует явного
  `OCRAG_TLS_BIND=0.0.0.0` и доступного домена.
- `apps/web/nginx.conf` использует docker DNS (`resolver 127.0.0.11`); на Kubernetes
  укажите `kube-dns` (встроенный комментарий в том же файле) — иначе прокси не будет
  резолвить `api`.
