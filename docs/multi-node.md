# Production и мультиузел: топологии, env, эксплуатация

- Статус: реализация A и B1–B5 есть; B6 закрыта в scope карточки, включая ручной
  двухпроцессный e2e, но полный ingest/restart e2e и smoke развёртывания остаются. Sec3 проверена
  пользователем на PostgreSQL 18 в Docker: integration suites и negative role test прошли,
  `pg_dump` от `ocrrag_admin` успешен; restore требует и теперь выполняет bootstrap до
  `pg_restore`. Локальные `make check` описаны в карточках документации; Docker здесь
  не проверен. Дорожка C (модели на
  отдельных машинах) кода не требует.
- Ниже описаны намеренная топология и текущая реализация; отдельные ограничения проверки
  отмечены явно. Расхождения — пожалуйста, репортите как баги.
- План и порядок работ: `docs/plans/production.md`; решения: `docs/adr/0073-production-topology.md`.
- 2026-11-22: текущая развёрнутая топология — `configs/pipeline/production-colab.yaml`
  (три модели на Colab T4, Postgres и OCR на Mac; см.
  [PRODUCTION_STACK.md §4.1](PRODUCTION_STACK.md)). Этот документ описывает контейнерный
  и многоузловой вариант и остаётся альтернативой, а не текущим рецептом.

## Быстрый старт (одна машина)

Это схема подготовки, **не smoke-тест**. До запуска отредактируйте `.env` и
`production.yaml`: отдельные секреты вместо всех placeholder, безопасные model endpoints
и их ключи, фактические доверенные proxy CIDR. `production.yaml` не подставляет env.
Без профиля `models` настройте внешние модельные адреса: имена `embed`, `ocr`, `rerank`,
`answerer` не существуют в базовом стеке без этого профиля. Для профиля `models`
проверьте образы, совместимость параметров серверов, веса и имена моделей: Compose и
шаблон указывают `gemma-4-E2B-it`, но образу нужен `llama.cpp` не старше `b12433` и файл
весов под этим именем. Paddle extra в Dockerfile
не устанавливается; при неудачной инициализации Paddle гибридный OCR может переключиться
на VLM, что меняет поведение и требует проверки логов и OCR. `/readyz` не проверяет модели.

Bootstrap ниже изменяет роли, пароли, привилегии и схемы БД; для существующих данных
сначала подготовьте backup и миграцию. `up --wait` требует Docker Compose v2 с поддержкой
этого флага. Скопированные примеры не готовы для production. Команды `cp` и `>` ниже
перезаписывают `.env`, `production.yaml` и `tokens.txt` — используйте их только при первой
подготовке; иначе сохраните существующие файлы. `set -a; . ./.env` выполняет файл как shell:
используйте только доверенный, совместимый с shell `.env`. После копирования обязательно
отредактируйте файлы **до** загрузки `.env` и запуска контейнеров.

```bash
cp .env.example .env
# В production сгенерируйте отдельные пароли для PostgreSQL и каждой роли:
# POSTGRES_PASSWORD, OCRAG_ADMIN_PASSWORD, OCRAG_STORE_PASSWORD,
# OCRAG_STATE_PASSWORD, OCRAG_KEYS_PASSWORD, OCRAG_AUDIT_PASSWORD.
umask 077; openssl rand -hex 32 > tokens.txt
cp configs/pipeline/production.yaml.example configs/pipeline/production.yaml
# Остановитесь и отредактируйте .env и production.yaml, затем продолжите.
set -a; . ./.env; set +a
# Production: сначала только DB, без host-публикации.
docker compose -f docker-compose.yml up -d --wait db
docker compose -f docker-compose.yml exec -T \
  -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD -e OCRAG_STATE_PASSWORD \
  -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 < scripts/db_roles.sql
docker compose -f docker-compose.yml up -d --build
# Для локального dev замените `docker compose -f docker-compose.yml` на `docker compose`;
# авто-подхватываемый override публикует DB только на 127.0.0.1:55432.
curl -fsS localhost:8000/readyz   # {"status":"ready"}
```

Web: `http://127.0.0.1:8080` (статика + прокси API на тот же origin). Для TLS-профиля
задайте `OCRAG_SITE_ADDRESS` и включите `docker compose -f docker-compose.yml --profile tls up -d`; профиль
выключен по умолчанию. Для реального домена выставьте `OCRAG_TLS_BIND=0.0.0.0`, откройте
80/443 снаружи и направьте DNS на хост; локальный `localhost` профиль — только smoke-test.
GGUF-веса для `--profile models` кладутся в `data/models/`.

## Быстрый старт (несколько узлов на одной машине — compose.multi.yaml)

Те же требования к секретам и proxy CIDR; в `compose.multi.yaml` нет профиля `models`,
поэтому в спеке нужны действующие внешние модельные endpoints, доступные каждой реплике.
Проверьте, что настройки `pg` не переопределены значениями `file/jsonl/fs` в `.env`.
Внешние модельные сервисы требуют защищённого канала и согласования обработки данных.

```bash
cp .env.example .env
umask 077; openssl rand -hex 32 > tokens.txt   # тот же файл будет на всех репликах (ro-mount)
cp configs/pipeline/production.yaml.example configs/pipeline/production.yaml
# Остановитесь и отредактируйте .env и production.yaml, затем продолжите.
set -a; . ./.env; set +a
docker compose -f compose.multi.yaml up -d --wait db
docker compose -f compose.multi.yaml exec -T \
  -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD -e OCRAG_STATE_PASSWORD \
  -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 < scripts/db_roles.sql
docker compose -f compose.multi.yaml up -d --build
curl -fsS localhost:8080/v1/readyz   # {"status":"ready",...}
docker compose -f compose.multi.yaml ps   # db + api ×2 (replicas) + web
docker compose -f compose.multi.yaml up -d --scale api=3   # рост — одной командой
```

Реплики `api` stateless: sessions, keys/audit, блобы и очередь заданий — в Postgres
(`OCRAG_*_BACKEND=pg`, `OCRAG_BLOBS=pg`), порты наружу не публикуют, edge — `web`
(одинаковый `tokens.txt` всем репликам — читается один раз на старте, ADR-0021). Для store,
sessions/jobs/blobs, keys и audit созданы отдельные роли/схемы (`ocrrag_store`,
`ocrrag_state`, `ocrrag_keys`, `ocrrag_audit`); `ocrrag_admin` обслуживает миграции и backup.
DSN стора задаётся только через `OCRAG_STORE_DSN`, а не в pipeline spec. Bootstrap создаёт
все схемы; приложение создаёт app tables своей ролью, кроме `audit.key_audit`, которую
создаёт bootstrap оператор. API, который
слушает не loopback, отказывается стартовать с паролем из примеров —
`ocrrag` в `.env`, в используемом `OCRAG_*_DSN` или в спеке (ADR-0074 §2); исключение —
`OCRAG_ALLOW_INSECURE_DB_PASSWORD=1` для dev-стенда.

На несколько **физических машин**: та же сборка образа, общий `tokens.txt`, DSN любого
бэкенда переопределяется через `OCRAG_*_DSN` (например, на внешний managed Postgres),
три реплики на разных хостах за одним LB — см. «Балансировка API». Спека `production.yaml`
и env обязаны совпадать между узлами (модель, namespace, бэкенды).

## TLS, доверенные прокси и заголовки края

Одноузловой стек имеет необязательный Caddy с авто-HTTPS: `OCRAG_SITE_ADDRESS=example.org`
и `docker compose -f docker-compose.yml --profile tls up -d`. Для публичного ACME challenge нужны DNS на этот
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

Отказы самого края — те, что nginx рисует без участия приложения (429 по лимиту, 502/503/504
при мёртвом или медленном upstream) — отдаются по-русски, а не стандартными страницами nginx.
Навигации получают страницу на бумаге продукта (`apps/web/public/busy.html` и `50x.html`,
шипятся вместе с бандлом вместе со своим `error.css`), а не-навигационные вызовы — конверт
`{"error": {code, message}}` из `location @edge_busy` / `@edge_down`: XHR не умеет показывать
страницу, а `lib/errors.ts` читает ровно этот конверт. Ответы upstream не перехватываются
(`proxy_intercept_errors` выключен), поэтому 5xx от API сохраняют свои коды и текст.
`tests/test_edge_error_pages.py` держит это соответствие, язык и то, что JSON-блоки не
объявляют собственный `add_header` (иначе они перестали бы наследовать заголовки сервера).

Модельные llama-server не публикуют порты и изолированы отдельной `internal`-сетью вместе
с API. Для `--profile models` замените placeholder `OCRAG_MODELS_API_KEY` и впишите то же
значение в `api_key` OCR, embedder, reranker и обоих answerer stages в `production.yaml`:
pipeline spec не интерполирует переменные среды. Compose допускает пустой ключ и примерный
placeholder; не полагайтесь на автоматический отказ и не запускайте профиль с ними. Внешнему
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

Разбор недоверенных загрузок (F-11) в compose вынесен из API: контейнер `worker`
(тот же образ, команда `ocrrag-worker`, очереди Postgres `SKIP LOCKED` + lease) парсит,
API только стейджит чанками в private-файлы и сабмитит. Контейнер воркера ограничен
(`mem_limit`, `pids_limit`, `cap_drop: ALL`, `no-new-privileges`, `read_only` + tmpfs);
кэши моделей в read-only греются заранее или монтируются. Профиль A (один доверенный
оператор) остаётся in-process: `OCRAG_PARSE_WORKER=off`.

### Несколько узлов

```
                 ┌──────────┐   ┌──────────┐
  web :8080 ─────┤  api #1  │   │  api #2  │ ...   (DNS с кешем, без affinity; health-check отдельно)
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
| Чанки, вектора, BM25 | Postgres (pgvector) | Postgres schema `store`, role `ocrrag_store` | `scripts/backup.sh` (`ocrrag_admin`) |
| Сессии/диалоги | JSONL `data/sessions/` | Postgres schema `state`, role `ocrrag_state` | с БД; JSONL — файлом |
| Задания ingest | журнал `data/jobs/*.json` | Postgres schema `state`, role `ocrrag_state` | с БД |
| Ключи, аудит | `keys.json`, `audit.jsonl` | schema `keys` / append-only `audit.key_audit`; role `ocrrag_keys` | с БД |
| Блобы загрузок | `data/uploads/` (FS) | B3a: общий mount; B3b: schema `state`, `bytea` (`OCRAG_BLOBS=fs\|pg`) | FS или БД соответственно |
| Page-cache растров | `data/cache/pages/` | то же, локально на каждом узле | не нужен (пересоздаётся) |
| Paddle / PDFium | in-process в API (профиль A) или в `worker` (compose) | `ocrrag-worker`: тот же образ, отдельный контейнер, очередь Postgres | — |
| Задания ingest (кто исполняет) | API in-process (`OCRAG_PARSE_WORKER=off`) | API сабмитит, `worker` исполняет (`OCRAG_PARSE_WORKER=on`) | — |
| Модели (llama-server) | локально или на GPU-хосте | пулы за nginx (`least_conn`) | — |
| Токены auth | `OCRAG_AUTH_TOKENS_FILE` на узле | тот же файл на всех узлах (secret/конфиг-менеджмент) | в управлении секретами |
| Rate-limit buckets | память процесса | память × N узлов; глобальный лимит — `limit_req` на LB | — |

Page-cache никогда не разделяется: это чистый кэш, ключ — хеш источника.

Все PG-пулы задают connection-level `statement_timeout=120s`, `lock_timeout=5s` и
`idle_in_transaction_session_timeout=60s`; серверные настройки Postgres не меняются. Для
внешней БД используйте `sslmode=verify-full` и доверенный `sslrootcert`; `sslmode=disable`
допустим только внутри изолированной compose-сети. 5432 не публикуется в base compose и
`compose.multi.yaml`; только local-dev `docker-compose.override.yml` публикует его на
`127.0.0.1:55432`.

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
| `OCRAG_MODELS_API_KEY` | примерный placeholder | ключ команд llama-server; такой же случайный ключ нужно вписать в `api_key` всех пяти соответствующих стадий спеки |
| `OCRAG_STORE_DSN` | loopback dev DSN / compose `db` | отдельная роль `ocrrag_store`; секрет не хранится в pipeline spec |
| Хосты моделей | compose `embed`/`rerank`/`answerer`/`ocr` | в спеке (`base_url`); без models-профиля — внешний GPU-хост |
| `OCRAG_SESSIONS_BACKEND` | `jsonl` | `pg` — сессии в Postgres (обязателен на N узлах) |
| `OCRAG_SESSIONS_DSN` | role `ocrrag_state` | сессии в schema `state`; в compose DSN отдельный, в N-mode роль state |
| `OCRAG_KEYS_BACKEND` | `file` | `pg` — ключи и аудит в Postgres (обязателен на N узлах) |
| `OCRAG_PARSE_WORKER` | `off` | `on` — API только сабмитит в pg-очередь, парсит `ocrrag-worker` (compose); `on` с file-журналом — отказ на старте |
| `OCRAG_MAX_CONCURRENT_UPLOADS` | `4` | слотов стейджинга на процесс; сверх — 503 с `Retry-After` |
| `OCRAG_KEYS_DSN` | role `ocrrag_keys` | ключи в schema `keys`; append-only audit в `audit.key_audit` |
| `OCRAG_KEYS_IMPORT` | — | одноразовый идемпотентный импорт `keys.json` при старте |
| `OCRAG_KEYS_MAX_TTL_DAYS` | `365` | максимальный срок нового ключа и продления; ключ без даты создаётся на 90 дней (или на меньший заданный максимум) |
| `OCRAG_BLOBS` | `fs` | `pg` — блобы `bytea` в Postgres; `fs` — общий mount (B3a). Page-кэш всегда локальный |
| `OCRAG_BLOBS_DSN` | role `ocrrag_state` | блобы в schema `state` |
| `OCRAG_UPLOADS_ROOT` | `data/uploads` | корень режима `fs`; на N узлах — общий mount |
| `OCRAG_JOBS_BACKEND` | `file` | `pg` — очередь заданий в Postgres (обязателен на N узлах) |
| `OCRAG_JOBS_DSN` | role `ocrrag_state` | очередь в schema `state` |
| `OCRAG_JOBS_IMPORT` | — | одноразовый идемпотентный импорт файлового журнала (`data/jobs`) в таблицу `jobs` при старте |
| `OCRAG_*_PASSWORD` | dev placeholder | разные роли для admin/store/state/keys/audit; задать отдельные случайные значения и создать роли `scripts/db_roles.sql` |

Все подключения применяют connection-level `statement_timeout=120s`, `lock_timeout=5s`
и `idle_in_transaction_session_timeout=60s`; это не меняет глобальные настройки Postgres.
Для внешней БД используйте `sslmode=verify-full` и доверенный `sslrootcert`; `disable`
допустим только внутри изолированной compose-сети. Порт 5432 в base compose и
`compose.multi.yaml` не публикуется; только авто-подхватываемый `docker-compose.override.yml`
даёт loopback-доступ для local dev. **Все бэкенды на всех репликах обязаны быть
одинаковыми** — раздельный выбор (file на одном узле, pg на другом) раздваивает состояние
молча (см. troubleshooting).

## Задания в Postgres (B4): что видит оператор

`OCRAG_JOBS_BACKEND=pg` превращает очередь в общую: любой узел берёт любое задание.
У узла две полосы — ингест и ходы диалога, в каждой одно задание за раз (ADR-0119 §5):
вопрос не ждёт чужой скан. Узел без `ChatService` ходы не берёт.
Захват — `SELECT ... FOR UPDATE SKIP LOCKED` под транзакцией, `attempts += 1`, lease 30 с;
писатель heartbeat'ит строку каждые 5 с (заодно читает флаг отмены). Узел, потерявший
lease (падение, зависание > 30 с), больше не может записать строку — она вернулась в
`queued` к тому моменту, когда sweeper это заметит, и её заберёт другой узел; юнит в
работе становится `pending` и выполняется заново идемпотентно. Это верно для документов:
ход диалога (`domain: turn`, `kind: ask`, ADR-0117) **не переигрывается** — вопрос уже
лежит в журнале, и второй ответ был бы вторым ответом на один вопрос. `reset_interrupted`
ставит такому ходу терминальное состояние (`failed`/`gave_up`), а `sweep_once` закрывает
его в журнале (`Interrupted`/`Cancelled`), чтобы экран не ждал вечно и печатал причину.
Повторённое задание — новый job (`retry_of`), как и раньше.

Леджер один, доменов два (ADR-0120): `domain: ingest` — загрузки и переобработка,
`domain: turn` — вопросы диалога. Домен принадлежит строке и виден в таблице колонкой
`domain` (журнал v6, ADR-0122), поэтому оператор спрашивает `SELECT domain, state,
count(*) FROM jobs GROUP BY 1, 2`, а очередь (`/v1/jobs`) отдаёт только ингест (ADR-0121).
Бюджеты у доменов свои и считаются **на весь кластер** под advisory lock: 33-е
незавершённое задание ингеста (`MAX_PENDING_JOBS=32`) или 17-й ход
(`MAX_PENDING_TURNS=16`) получает `429 JobQueueFull` независимо от того, на какой узел
попало, — стопка документов больше не съедает бюджет вопросов и наоборот. Отмена (в т.ч.
с другого узла) видна писателю на ближайшем heartbeat (≤ 5 с); остановка хода идёт
своим маршрутом (`POST /v1/ask/stop`, скоуп `ask`). После `MAX_ATTEMPTS` (3) sweeper
ставит точку: задание честно `failed` с сохранёнными выполненными юнитами.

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
- **`pg` (для N узлов без общего раздела)** — `OCRAG_BLOBS=pg`, DSN роли
  `ocrrag_state` (в compose default указывает на `db:5432/ocrrag`). Таблица `blobs`
  создаётся app-role идемпотентно после того, как оператор bootstrap создал schema `state`.
  Синхронный probe: недоступная БД останавливает сервис, как нечитаемый `keys.json`.
  Байты входят в backup schema `state`, но база пухнет на размер корпуса — осознанный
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
резолвит `api` через docker DNS (`resolver 127.0.0.11 valid=10s` и переменная в
`proxy_pass`). Это не активный health-check: DNS может кешироваться, а доступность
каждой реплики и поведение при отказе нужно проверять отдельно. На несколько машин —
внешний LB с health-check на `/readyz`, least_conn, без affinity (состояние в Postgres).
Следующий фрагмент иллюстративный: сертификаты, `limit_req_zone`, сеть и политика доверия
прокси должны быть настроены отдельно, это не готовый конфиг:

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
        limit_req zone=ocrrag burst=40 nodelay;   # per-IP на этом LB, общий для API-узлов за ним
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

Колонки `jobs.domain` и `jobs.kind` — генерируемые (`GENERATED ALWAYS AS … STORED`,
журнал v6, ADR-0122): значение считает база из payload, поэтому миграция остаётся
expand-изменением, а реплика со старым кодом, вставляющая строку без этих полей, не
падает и не оставляет строку без домена. `ADD COLUMN … GENERATED` один раз
перезаписывает таблицу под `ACCESS EXCLUSIVE` — для `jobs` это секунды.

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

В репо есть скрипты: `scripts/backup.sh [target-dir]` (pg_dump custom format
только схем `store/state/keys/audit` как `ocrrag_admin` + tar volume с исключением `cache/`,
самопроверка архивов) и `scripts/restore.sh <dump> <tgz>`: сначала `db_roles.sql` создаёт
роли и схемы, затем `pg_restore --clean --if-exists` выполняется как `ocrrag_admin`, после
чего bootstrap повторно применяет владельцев и grants. Перед backup роли должны быть
созданы через `scripts/db_roles.sql`; PostgreSQL 18 restore в чистую БД проверен этим
порядком. Скрипты — bash; backup создаёт новую копию, restore — разрушительная операция:
остановите запись и убедитесь, что дамп свежий. Оба скрипта жёстко выбирают
`docker-compose.yml` и не являются инструкцией для `compose.multi.yaml`, внешней БД или
отдельных mounts. `backup.sh` дополнительно требует host `pg_restore`; дамп и tar снимаются
последовательно без общей атомарной точки, поэтому при живой записи могут расходиться.
Токены, `.env`, локальная production-спека и внешние mounts не входят в эти архивы.

Backup сначала проверяет наличие пароля и команд, создаёт временные файлы в целевом
каталоге с `umask 077`, проверяет список дампа и архив и публикует пару файлов с общим
временным штампом и случайным суффиксом: `ocrrag-<id>.dump` и `ocrrag-data-<id>.tgz`.
Каталог должен поддерживать hard links; его существующие разрешения скрипт не меняет.
При обработанной ошибке удаляются только временные и собственные частично опубликованные
файлы; внезапное отключение или `SIGKILL` может оставить скрытый временный каталог или
неполную пару. Публикация двух файлов не атомарна: выбирайте и храните **оба файла с одним
id** и контролируйте права каталога и копий вне хоста. Проверка списка дампа и gzip/tar
не заменяет проверку восстановления и не подтверждает согласованность DB и файлов.

`restore.sh` — разрушительная операция **без интерактивного подтверждения**. Перед
остановкой api/web он проверяет аргументы, читаемость файлов, наличие пяти паролей,
целостность gzip, читаемость tar и список дампа через `pg_restore` в работающем контейнере
`db`. Нужны host `gzip` и `tar`, работающий Compose и DB-контейнер с `pg_restore`;
`pg_restore` на хосте для restore не требуется. Принимаются абсолютные и относительные
пути (от корня репозитория), но путь к tar с `:` и пути с переводами строк отклоняются
из-за синтаксиса Docker bind и обработки shell.
Используйте только проверенные доверенные архивы: эти проверки не проверяют безопасность
содержимого tar, полную целостность и совместимость payload дампа или состояние БД.

Восстановление **не является точной заменой текущего состояния**: скрипт удаляет только
`uploads`, `sessions`, `jobs`, `keys.json`, затем извлекает архив поверх остальных файлов.
`pg_restore --clean` очищает только объекты дампа; посторонние объекты БД и файлы
(например, старый `audit.jsonl`) могут остаться. Поэтому используйте отдельно проверенные
чистые целевую БД и data volume; скрипт сам их чистоту не проверяет. Если ошибка произошла
после остановки, сервисы остаются остановленными, а БД/данные могут быть частично изменены;
автоматического отката нет. Preflight и пути покрыты тестами с фейковым Docker, но новая
версия скрипта ещё не проверена с реальным Compose/PostgreSQL. На нескольких узлах нужна
отдельно спланированная и проверенная процедура.

| Что | Как | Период | Проверка восстановления |
|---|---|---|---|
| Postgres state schemas (`store`, `state`, `keys`, `audit`) | `scripts/backup.sh` как `ocrrag_admin` | ежедневно, 14 дней хранения | квартальный restore тестом `scripts/restore.sh`; `/v1/readyz` = ready |
| Блобы `data/uploads/` (режим `fs`) | `rsync -a --delete` в другое место | ежедневно | выборочная сверка `sha256sum` vs `document_by_hash` |
| `keys.json`, токены, nginx-конфиг | в секрет-хранилище/конфиг-менеджменте | при изменении | — |
| Спеки `configs/pipeline/*.yaml` | git | — | — |

Восстановление на чистую машину: `git clone` → `.env` из секрет-хранилища → поднять DB
→ выполнить `scripts/db_roles.sql` bootstrap-superuser'ом → `scripts/restore.sh`
(дамп восстанавливается `ocrrag_admin`, роли/grants затем переприменяются) → поднять API
и web → `readyz` → выборочный `/v1/search` по известному запросу. Блобы в `pg`
восстанавливаются вместе с schema `state`; отдельного шага нет.

## Обновление реплик и ротация токенов

Compose сам по себе не подтверждает rolling update без простоя. Сокращение `--scale api=1`
и обратное увеличение до двух **не гарантирует** пересоздание оставшейся реплики и чтение
новых токенов. Поэтому прежнюю последовательность масштабирования нельзя считать ротацией.

Для ротации сначала добавьте новый токен, сохранив старый, и доставьте файл всем узлам.
Каждая реплика читает файл при старте. Нужны отдельно проверенные вывод экземпляра из LB,
перезапуск, readiness и проверка нового токена на каждой реплике, затем такой же проход
после удаления старого токена. Для одной Compose-машины документированной и проверенной
здесь zero-downtime процедуры нет: запланируйте окно обслуживания или используйте
оркестратор с проверенным drain/health-check. Не обещается сохранение всех in-flight
запросов; поведение заданий зависит от lease и состояния очереди.

## Лимиты

| Что | Где | Значение |
|---|---|---|
| Rate limit (ask/ingest/read/admin) | в процессе, на узел | `OCRAG_RATE_LIMIT_*`; общий на кластер счётчик не вводится by design |
| Лимиты края | nginx web | 25 req/s + burst 50, POST 5 req/s + burst 10, 64 соединения/IP; 429 при превышении |
| Лимит запросов по IP | внешний LB | `limit_req` в nginx из примера требует настройки зоны; это per-IP на одном LB, не общий счётчик всего кластера |
| Незавершённые задания (`queued` + `running`) | Postgres, кластер | Независимые лимиты: `MAX_PENDING_JOBS=32` для ингеста, `MAX_PENDING_TURNS=16` для ходов диалога (ADR-0120); сверх лимита своего домена — `429 JobQueueFull` |
| Попытки ingest | задание | `MAX_ATTEMPTS=3` → честный `failed`, выполненные юниты сохранены |

## Устранение типичных проблем

| Симптом | Вероятная причина | Действие |
|---|---|---|
| `/readyz` = 503 `{reason: pipeline}` / store | пайплайн или store не отвечает | логи `api`, `pg_isready`; модели проверяются отдельно |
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
| Web проксирует только на одну реплику | DNS, кеш или конфигурация upstream | проверить разрешение `api`, кеш DNS и распределение в конкретном развёртывании |
| 502 от `web` после обновления api | web смотрит на несуществующий контейнер до ресоздания api | `docker compose restart web` (порядок в `up -d`, но IP api меняется при пересоздании) |
| Апстрим отдаёт 502 на rerank/embed | мёртвый экземпляр модели или LB | проверить модель и настройки LB; пример `proxy_next_upstream` выше не означает, что он развёрнут |
| ingest/ask → 503 (TransientError) при живом `/readyz` | модель недостижима (embed/rerank/answerer/OCR); пайплайн собирается без моделей | проверить `base_url` в спеке и `/health` модели; `docker compose logs api` |
| `429 JobQueueFull` под нагрузкой | достигнут лимит незавершённых заданий в домене запроса | дождаться завершения или отменить ненужное задание в том же домене; отмена хода не освободит место для загрузки и наоборот |
| API отказывает стартовать с `OCRAG_TRUSTED_PROXIES` | token mode на non-loopback без списка доверия | назвать сети непосредственного proxy/LB; не задавать `0.0.0.0/0` |
| клиентский IP всегда равен адресу прокси | proxy peer отсутствует в `OCRAG_TRUSTED_PROXIES` | добавить точный peer CIDR и проверить `X-Forwarded-For` |
| Caddy не выпускает сертификат | DNS/ports/bind не доступны из Интернета | проверить A/AAAA, 80/443 и `OCRAG_TLS_BIND=0.0.0.0`; `localhost` не для публичного TLS |
| модель отвечает 401 или API получает 401 от модели | ключи в env и pipeline spec расходятся | синхронно заменить `OCRAG_MODELS_API_KEY` и ключи во всех стадиях спеки |
| 403 `paths` на токене | `paths`-ингест локальный по дизайну (ADR-0033) | грузить через `POST /v1/documents` |

## Ограничения (честно)

- Integration-тесты требуют **отдельной одноразовой тестовой БД**: bootstrap меняет роли
  и схемы, а `apps/api/tests/test_schema_bootstrap.py` удаляет таблицы в контексте своего
  подключения. Не направляйте тестовые DSN на production или общую БД.
- Карточки B1–B3 имеют статус `doing`; описание реализации не доказывает все DoD. См.
  [сверку](audits/2026-11-10-production-b1-b3.md) и ранее записанные условия проверок.

- Scope карточки B6 завершён: её отчёт описывает ручной двухпроцессный e2e, а
  интеграционный тест поднимает две реплики одновременно на пустой базе и проверяет
  общий bootstrap (ключи, jobs, blobs, sessions, store). Полный сквозной ingest с
  разделением юнитов и рестартом узла посреди OCR автоматического теста не имеет: это ручной стенд, кластерные свойства журнала доказаны тестами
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
