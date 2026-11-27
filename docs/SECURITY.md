# SECURITY — модель угроз, реестр находок и базовые правила

- Статус: accepted (базовая линия); sec3 PostgreSQL 18 validation подтверждена пользователем; F-01 остаётся частичной находкой, F-02 и F-18 закрыты
- Базовая линия аудита: `d65fedd` (ветка `arena/9ed56eda-ocrrag`), статическое ревью кода,
  конфигов, compose-топологии и CI. Без пентеста, без фаззинга парсеров, без сканирования CVE
- Решение: `docs/adr/0074-security-hardening.md`
- План закрытия: см. разделы 5–7 этого документа и `docs/adr/0074-security-hardening.md`
- Тенантность (F-08): `docs/adr/0075-tenancy-row-acl.md`
- Как сообщить об уязвимости: `SECURITY.md` в корне репозитория

Этот документ — источник истины о том, **что считается безопасным поведением системы**.
Проза поясняет; проверяют поведение тесты. Негативные тесты перечислены в строках реестра
F-xx (§4) и в тасках `sec*`.

## 1. Границы доверия

Всё, что пересекает границу, считается недоверенным, пока не проверено. Границ пять, и у
каждой свой набор контролей.

| # | Граница | Что пересекает | Кто проверяет |
|---|---|---|---|
| T1 | браузер → web-край (nginx) | статика SPA, `Authorization: Bearer`, multipart-загрузка | nginx (лимит тела, заголовки), затем API |
| T2 | web-край → API (Litestar) | тот же запрос, проксированный; `X-Forwarded-*` | `_guard` в `apps/api/src/ocrrag_api/app.py`: аутентификация → авторизация → лимит |
| T3 | API/services → Postgres | SQL, role-specific DSN, TLS mode | параметризованные запросы; отдельные store/state/keys роли и admin/audit roles; app роли не создают схемы и гранты (F-02/sec3) |
| T4 | API → модельные серверы (llama-server, VLM-OCR) | HTTP: эмбеддинги, реранк, промпты, страницы | `base_url` только из спеки (данные, не ввод пользователя); аутентификации на серверах нет (F-15) |
| T5 | недоверенный документ → OCR/чанкер/эмбеддер/ответчик | байты PDF/PNG, распознанный текст, таблицы | лимиты размера и страниц, sniff сигнатур, изоляция разметки промпта; песочницы нет (F-11) |

Для T3 оператор запускает `scripts/db_roles.sql` до старта приложения: скрипт создаёт все
схемы (`store`, `state`, `keys`, `audit`), расширение и роли. Затем app-role создают
таблицы только в своей схеме; исключение — `audit.key_audit`, которую создаёт bootstrap,
а app-role ключей может только читать и добавлять строки (без UPDATE/DELETE). Backup и
restore выполняются отдельной `ocrrag_admin` ролью. Внешняя БД требует TLS DSN с
`sslmode=verify-full` и доверенным `sslrootcert`; `sslmode=disable` допускается только
для изолированной compose-сети.

Работа переживает запрос: ход диалога — задача в леджере (ADR-0117), а не тело
HTTP-ответа. Для T2 это значит, что токен со `ask` создаёт работу, которая продолжается
после обрыва соединения: остановить её может только владелец диалога через
`POST /v1/ask/stop` (чужой получает `cancelled: false` и 404 на подписке), а подписаться
на неё — только тот, кто видит диалог (F-21).

Отдельный случай T5 — **текст документа как источник инструкций** (F-14): всё, что попало в
индекс, потенциально пытается управлять ответом. Это не дефект реализации, а свойство RAG;
см. «Остаточные риски».

**Что не является границей доверия:** спека пайплайна (`configs/pipeline/*.yaml`) и файлы
конфигурации плагинов — это доверенный ввод оператора (ADR-0056: механизм, не политика).
Кто может писать спеку, тот может включить любой установленный плагин, поэтому спека
никогда не принимается по HTTP и не интерполирует переменные окружения.

## 2. Ассеты

| Актив | Где живёт | Цена утечки |
|---|---|---|
| Корпус документов и производные (чанки, вектора, canonical-страницы) | Postgres (`plugin-store-pgvector`), блобы (`OCRAG_BLOBS=fs|pg`) | полная: это содержимое документов |
| API-ключи и токены | `keys.json`/`audit.jsonl` или schema `keys` + `audit.key_audit` в Postgres; `tokens.txt` (ro-mount) | полный контроль над API в рамках scopes ключа |
| Сессии и журнал заданий | JSONL на узле или schema `state` (`sessions`/`session_events`/`jobs`/blobs) в Postgres | история вопросов, имена файлов, содержимое payload |
| Отзывы и переданный контекст | Postgres schema `state`, `session_feedback`; резервные копии | вопросы, ответы, цитаты, результат эскалации и комментарии, явно отправленные проверяющему |
| Сообщения об ошибках | Postgres schema `state`, `error_reports`; резервные копии | добровольный комментарий, категория, статус и идентификатор запроса |
| Трейсы answerer'ов | `trace_path` из конфига плагина | промпты и ответы целиком (F-12) |
| Секреты БД | `.env`; role-specific DSN в env, не pipeline spec | доменный доступ по роли; admin credentials остаются операторскими |

Доступ к отзывам ограничен отдельным `feedback:read`, который не выдаётся обычным
токенам по умолчанию. Отправлять отзыв с `ask` может только владелец сессии, при явном
согласии; снимок строится сервером под блокировкой строки сессии, а удаление сессии
каскадно удаляет отзывы. В локальном режиме `off` действуют все права локального процесса.
JSONL-бэкенд отзывы не поддерживает. Это не разграничивает доступ к документам корпуса
(F-08) и не добавляет аудит чтения отзывов (F-13). Примените правила доступа и хранения к
выгрузкам и резервным копиям; отдельного автоматического срока хранения нет.

Сообщения об ошибках независимы от диалогов: удаление диалога их не удаляет. Только
`ask` может отправить сообщение с явным согласием, `feedback:read` — прочитать или
удалить его. Нет автоматического срока хранения, оператор должен регулярно удалять
обработанные записи и учитывать резервные копии. Новый технический журнал ошибок HTTP и
потоков не пишет сообщения исключений и использует хеш request ID. Это не гарантия для
всех существующих журналов: обработчики заданий, readiness и плагины по-прежнему могут
журналировать исключения, пути и идентификаторы; журналы требуют ограничения доступа и
отдельного пересмотра перед передачей внешним системам. Ранее сохранённые ошибки в сессиях
могут содержать текст исключения; новые не записывают его в атрибуты неуспешного ответа.

## 3. Акторы

- **Владелец деплоя / оператор** — доверенный полностью: читает `.env`, пишет спеку,
  монтирует `tokens.txt`. От него защищаться бессмысленно, но его ошибки обязаны быть
  fail-closed (F-01, F-03).
- **Легитимный пользователь API** — доверенный в рамках своих scopes. Не доверен в части
  «прочитать чужое» (F-08) и «сломать сервис объёмом» (F-09, F-10).
- **Анонимный сетевой клиент** — не доверен ни в чём. Сегодня без токена доступны только
  `/healthz`, `/readyz`, `/info` (F-07) и попытки аутентификации (F-06).
- **Документ** — не доверен как данные и как текст (F-11, F-14).
- **Установленный пакет** — не доверен: плагины грузятся через entry points, `ep.load()`
  выполняет произвольный код установки (F-17).

## 4. Реестр находок

Нумерация `F-xx` постоянная: на неё ссылаются ADR, план и таски (прецедент — «security
audit F-13» в `apps/api/src/ocrrag_api/ratelimit.py`).

Severity: **crit** = эксплуатация без учётки или полная потеря конфиденциальности либо
целостности; **high** = потеря контроля при реалистичных условиях; **med** = требует
условий или ошибки оператора; **low** = гигиена.

| ID | Sev | Находка | Доказательство в коде | Статус | Таск |
|---|---|---|---|---|---|
| F-01 | crit | Примерные пароли остаются в dev template; оператор должен заменить bootstrap и role passwords перед production | `.env.example`, `apps/api/src/ocrrag_api/dsn_policy.py`, `docker-compose.yml`, `docker-compose.override.yml` | partially: app DSN fail-closed guard есть; DB port закрыт в base/multi compose и loopback-only в dev override; sec3 role boundary проверена на PostgreSQL 18; примерные bootstrap/role passwords нельзя использовать в production | `sec0-hardening-zeros`, `sec3-db-boundary` |
| F-02 | high | Общая роль Postgres на корпус, ключи, сессии, задания и блобы позволяла утечке любого DSN читать всё | `scripts/db_roles.sql`, role-specific DSN в Compose, `apps/api/tests/test_db_roles.py` | closed: отдельные roles/schemas и DSN; на PostgreSQL 18 негативный тест подтвердил отсутствие SELECT у `ocrrag_keys` на `store.chunks`; integration suites зелёные | `sec3-db-boundary` |
| F-03 | high | TLS опционален и не включён в обычном запуске; `X-Forwarded-For`/`Proto` можно доверять только явно названным сетям прокси | `docker-compose.yml` (`tls` profile), `apps/api/src/ocrrag_api/edge.py`, `docs/multi-node.md` | partially: Caddy HTTPS-профиль и fail-closed proxy allowlist добавлены; HTTP loopback остаётся default | `sec1-transport-headers` |
| F-04 | high | Токен браузера в `localStorage` (долгоживущий bearer, доступен любому скрипту); HSTS действует только при включённом TLS-профиле | `apps/web/src/lib/token.ts`, `apps/api/src/ocrrag_api/routes/auth.py`, `apps/web/nginx.conf`, `deploy/Caddyfile` | partially: bearer теперь только в памяти вкладки, восстановление — HttpOnly `SameSite=Lax` cookie + CSRF; HSTS требует включённого TLS-профиля | `sec1-transport-headers`, `sec2-token-lifecycle` |
| F-05 | high | Bootstrap-токены и API-ключи могут жить дольше нужного; plain legacy-строки `tokens.txt` по совместимости не истекают, а ротация файла требует рестарта | `apps/api/src/ocrrag_api/auth.py`, `apps/api/src/ocrrag_api/keys.py`, `apps/api/src/ocrrag_api/keys_pg.py` | partially: `tokens.txt` поддерживает `expires`/`scopes`, истёкший токен даёт 401 и warning fingerprint без секрета; новые ключи получают 90-дневный срок и configurable max, но старые plain token lines надо мигрировать вручную | `sec0-hardening-zeros`, `sec2-token-lifecycle` |
| F-06 | med | API бюджеты in-memory на процесс: в `compose.multi.yaml` бюджет умножается на число реплик; внешний слой ограничивает частоту и долгие соединения per-IP | `apps/api/src/ocrrag_api/app.py` (`_charge_failed_auth`), `apps/web/nginx.conf`, `apps/api/src/ocrrag_api/edge.py` | partially: адрес клиента защищён trusted-proxy allowlist, nginx добавляет per-IP `limit_req`/`limit_conn`; общего кластерного счётчика нет | `sec0-hardening-zeros`, `sec1-transport-headers` |
| F-07 | med | `/info` публичен и раскрывает namespace, хэши индекса/пайплайна и имена плагинов — бесплатный фингерпринт деплоя | `apps/api/src/ocrrag_api/routes/health.py`, `app.py` (`public_paths`) | closed: `/info` за токеном в режиме `token`, `/readyz` не называет namespace | `sec0-hardening-zeros` |
| F-08 | crit | Документы и корпус не изолированы по принципалу: `namespace` выводится из спеки, любой токен со `search`/`ask` читает весь корпус, с `ingest` — удаляет и переиндексирует чужое. Изолированы только сессии и задания | `packages/core/src/ocrrag_core/pipeline_identity.py` (`derive_namespace`), `packages/core/src/ocrrag_core/pipeline_catalog.py:84-115`, `services/src/ocrrag_services/use_cases/retrieval.py`, `documents.py`; контраст — `services/src/ocrrag_services/journal.py` (`check_session_owner`) | closed: владелец — данные в `attrs["owner"]`, штамп сервером (`stamp_owner_attrs`), фильтр слит сервером (`merge_owner_filter`, пересечение, чужое=404 без 403-оракула); второй слой — RLS `SET LOCAL ocrrag.owner` + индекс `(ns,owner)`; `OCRAG_TENANCY=single` по умолчанию no-op; негативные тесты 13–18 (`services/tests/test_tenancy_pg.py`) | `sec6-tenancy-acl` |
| F-09 | med | Загрузка целиком в памяти (до 64 МиБ + 1 на запрос), глобального лимита конкурентности нет | `apps/api/src/ocrrag_api/private_fs.py` (чанки 64 КиБ в 0600 staging, обрыв на `MAX_UPLOAD_BYTES+1`), `apps/api/src/ocrrag_api/app.py` (`OCRAG_MAX_CONCURRENT_UPLOADS=4`, семафор, сверх — 503) | closed: multipart читается чанками в private staging 0600 с обрывом на лимите; конкурентность ограничена семафором процесса, лишние получают 503 с `Retry-After`; негативные тесты 22 в `tests/security/test_parse_isolation.py` | `sec4-untrusted-input` |
| F-10 | med | `Image.open(...).convert("RGB")` без явного `Image.MAX_IMAGE_PIXELS` — декомпрессионная бомба отрабатывает до любого ресайза | `packages/lib-pdf/src/ocrrag_lib_pdf/render.py:213`, `packages/plugin-ocr-paddle/src/ocrrag_plugin_ocr_paddle/backend.py:314`, `raster.py:15`, `services/src/ocrrag_services/regions.py:70`, `services/src/ocrrag_services/use_cases/pages.py:281,459` | closed: бюджет 100 Мп объявлен в `packages/lib-storage/src/ocrrag_lib_storage/images.py`, все шесть точек декодирования идут через `open_image`, отказ по заголовку (`ImageTooLarge` → 422) | `sec0-hardening-zeros` |
| F-11 | high | Недоверенные PDF/PNG разбираются в процессе API нативными библиотеками (pdfium, paddle), без песочницы и без отдельного воркера; лимит контейнера по памяти/CPU не задан | `apps/worker/` (`ocrrag-worker`: тот же образ, отдельный контейнер, очередь Postgres `SKIP LOCKED`+lease), `docker-compose.yml`/`compose.multi.yaml` (`mem_limit`, `pids_limit`, `cap_drop: ALL`, `no-new-privileges`, `read_only`+tmpfs), `OCRAG_PARSE_WORKER` | closed: парсинг вынесен в `ocrrag-worker` с лимитами контейнера; API при `OCRAG_PARSE_WORKER=on` только стейджит и сабмитит (`consume=False`); профиль A остаётся in-process (`off`); песочница уровня ядра остаётся принятым риском §8 | `sec4-untrusted-input` |
| F-12 | med | Трейсы answerer'ов пишутся мимо `private_fs` с правами по умолчанию, хотя содержат промпты, контекст и ответы | `packages/plugin-answerer-plain/**` (в проде) и `labs/ocrrag_plugin_answerer_agent/**` (вынесен из воркспейса, ADR-0115) (`trace_path` → `open_private` 0600, родитель 0700, отказ при group/world-writable каталоге на setup) | closed: оба answerer'а пишут трейсы 0600 через `ocrrag_lib_fsutil`, старый 0644 подтягивается, общий каталог отказывается на старте; негативные тесты 21 в `tests/security/test_parse_isolation.py` покрывают прод-плагин, labs-копия в гейт не входит | `sec4-untrusted-input` |
| F-13 | med | Аудит только операций с ключами: чтения корпуса, ingest, delete, правки метаданных не журналируются; общий request-id и отказоустойчивый след отсутствуют | `services/src/ocrrag_services/audit.py` (журнал `request_id, at, subject, key_id, scope, action, resource, result, bytes, status`; `jsonl` best-effort, `pg` в транзакции под `ocrrag_audit`), `apps/api/src/ocrrag_api/audit.py` (middleware поверх всех роутов), `GET /v1/audit`, `apps/api/src/ocrrag_api/logging.py` (redaction-фильтр root logger), `scripts/db_roles.sql` (`audit.operations`); `ratelimit.py:1` упоминает F-13 как основание лимитов | closed: операции journaled (ingest/delete/update_meta/reads/search/ask + подписка `GET /ask/stream` и стоп `POST /ask/stop`/keys), `X-Request-Id` в ответе/логe/аудите, redaction покрыт тестом, негативные тесты 19–20 | `sec7-audit-trail` |
| F-14 | med | Prompt-инъекция через индексированный документ: митигации защищают целостность (цитаты только по показанным чанкам, `escape_structure`), но не конфиденциальность и не поведение агента | `packages/lib-answer/src/ocrrag_lib_answer/hits.py`, `messages.py`, `packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/answerer.py`, `labs/ocrrag_plugin_answerer_agent/answerer.py` (единственный инструмент — search, бюджеты) | partially | `sec8-injection-defense` |
| F-15 | med | Модельные серверы llama-server/VLM принимают общий API-ключ и изолированы в compose `internal` сети; при внешнем провайдере корпус уходит третьей стороне без договора в коде | `docker-compose.yml` (профиль `models`, `model-backend`), `configs/pipeline/production.yaml.example`, `configs/pipeline/production-colab.yaml` (модели на арендованной Colab T4), `labs/mlx_servers.py` + `labs/mlx_rig.sh` (стенд на MLX: слушает только loopback, ключа нет, вне compose) | partially: ключ и изоляция реализованы в локальном profile; labs-стенд MLX вне контура и не деплоится; Colab-топология гонит текст документов и фрагменты через чужую VM — соединение только SSH-туннелем на loopback и без ключа, сессия эфемерная, но это обработка у третьей стороны, которую оператор принимает отдельно; оператор обязан заменить placeholder, проверить непустой ключ (Compose не запрещает пустое значение) и согласовать внешнего провайдера | `sec1-transport-headers` |
| F-16 | high | Supply chain: образы без digest (`ghcr.io/ggml-org/llama.cpp:server`, `pgvector/pgvector:pg17`), в CI нет `pip-audit`/`npm audit`/`trivy`/`bandit`/`semgrep`/`gitleaks`, нет Dependabot, SBOM и подписи | `docker-compose.yml:17,81-114`, `compose.multi.yaml:21`, `Dockerfile` (база `python:3.12-slim`), `.github/workflows/ci.yml` (джобы `check`, `integration`, `web`) | closed: образы digest-пины (sec0); `security`-джоба в CI (`pip-audit`, `npm audit --omit=dev`, `bandit`, `semgrep` python/security-audit/owasp-top-ten, `trivy fs`+`image`, `gitleaks`, гейт HIGH/CRITICAL); Dependabot (uv/npm/docker/actions, weekly); релиз публикует CycloneDX SBOM и подпись cosign; compose `read_only` rootfs + `tmpfs` | `sec5-supply-chain` |
| F-17 | med | Плагины грузятся через entry points: `ep.load()` выполняет код любого установленного распределения; allowlist имён плагинов в спеке отсутствует | `packages/core/src/ocrrag_core/registry.py`, `packages/core/src/ocrrag_core/spec.py` (`yaml.safe_load`) | closed: `Registry.load(allow=...)` пропускает entry points, не названные в спеке (их код не выполняется); `Registry.require_spec` отклоняет неизвестный плагин `ConfigError` на старте; тест 23 | `sec5-supply-chain` |
| F-18 | low | Нет `SECURITY.md`, модели угроз, негативных security-тестов в гейте и процесса раскрытия | корень репо (`SECURITY.md`), `tests/security/`, `.github/workflows/{ci,nightly}.yml` | closed: политика раскрытия опубликована в `SECURITY.md`, негативный сьют `tests/security/` в CI-гейте, nightly-фаззинг настроен, правило ревью угроз в `CONVENTIONS.md` §5/§7, `docs_check` валидирует реестр F-xx | `sec9-security-process` |
| F-19 | low | Идентификатор задания — `token_hex(6)` (48 бит): угадываемо, смягчено owner-проверкой по `subject` | `apps/api/src/ocrrag_api/routes/jobs.py`, `journal.py` | accepted | — |
| F-20 | high | Ключ `owner` не зарезервирован в `attrs` документа: метаданные принимают любые ключи, кроме `PROVENANCE_ATTRS`, поэтому владелец документа может переназначить собственника (и тем самым расширить или передать доступ) — сегодня поля нет, но резервирование обязано появиться вместе с тенантностью | `services/src/ocrrag_services/use_cases/documents.py:213,258`, `services/src/ocrrag_services/policy.py:59-68`, `apps/api/src/ocrrag_api/schemas.py:117-123` | closed: `owner` в `PROVENANCE_ATTRS`, запись только сервером; `*` — только `corpus:admin` (`_check_owner_write`, каталог пропускает лишь `*`); чтение `*` — всем, управление — никому кроме admin; без owner строка невидима до backfill (`OCRAG_TENANCY_BACKFILL_OWNER`); тесты 16/18 | `sec6-tenancy-acl` |
| F-21 | med | Ход диалога стал задачей очереди: `POST /v1/ask/stream` с `session` пишет задачу в леджер и отказывает второму вопросу (`409 TurnRunning`), появились `GET /v1/ask/stream?session=` (подписка, реплей ответа) и `POST /v1/ask/stop`; остановка чужого хода была бы отказом в обслуживании владельца, а подписка — утечкой чужого ответа | `apps/api/src/ocrrag_api/routes/ask.py` (`ask`, `attach_turn`, `stop_turn`), `services/src/ocrrag_services/jobs/turns.py:287,326` (`turn_for_session`, `cancel_turn`: `job.subject`, `principal.require("ask")`), `services/src/ocrrag_services/jobs/pg_schema.py` (частичный индекс `jobs_one_active_turn`) | closed: чужой диалог даёт `cancelled: false` и 404 на подписке (не 403), скоуп `ask` проверяется в use case, второй вопрос получает 409 на всех транспортах реплики (буферизованный ход держит диалог через `TurnQueue.inline_turn`), оба новых пути журналируются (F-13); негативный тест `test_a_foreign_dialogue_cannot_be_stopped_or_watched` | `s2-queued-turns` |
| F-22 | high | Журнал операций писался после тела ответа: отказ журнала в профиле B не мог дать `503` (клиент получал `200`, соединение рвалось); часть изменяющих маршрутов не журналировалась, `GET …/layout` шёл как `update_meta` | `apps/api/src/ocrrag_api/audit.py`, `services/src/ocrrag_services/audit.py` | closed: строка пишется на `http.response.start`, `AuditFailure` → `503` + `Retry-After`; неизвестный изменяющий маршрут — действие `write` (ADR-0119 §1); `apps/api/tests/test_audit_journal.py` | `sec10-backend-review-fixes` |
| F-23 | high | `POST /v1/auth/refresh` — публичный путь мимо guard: перебор ключей без ограничения частоты | `apps/api/src/ocrrag_api/routes/auth.py`, `apps/api/src/ocrrag_api/throttle.py` | closed: отказ `refresh` и каждый `logout` списывают бюджет `auth` по адресу клиента, дальше `429` (ADR-0119 §2); `tests/security/test_browser_session.py` | `sec10-backend-review-fixes` |
| F-24 | med | Ошибка БД ключей превращалась в `KeyInvalid` (`400`) с фрагментом SQL в ответе; у пула не было таймаута — недоступная БД держала запрос 30 с | `services/src/ocrrag_services/keys/pg.py`, `services/src/ocrrag_services/keys/model.py` | closed: `KeyStoreUnavailable` → `503` + `Retry-After` без текста драйвера, ожидание пула 5 с (ADR-0119 §3); `services/tests/test_keys_pg_outage.py`, `tests/security/test_browser_session.py` | `sec10-backend-review-fixes` |
| F-25 | high | «Выйти» не завершал сессию: маршрута выхода не было, refresh-cookie жила до 90 дней и перезагрузка возвращала ключ | `apps/api/src/ocrrag_api/routes/auth.py` (`logout`), `apps/web/src/lib/account.ts`, `apps/web/src/lib/session.ts` | closed: `POST /v1/auth/logout` гасит refresh- и CSRF-cookie, веб зовёт его до перезагрузки (ADR-0119 §4); остаток — ключ лежит в cookie (ADR-0074 §4), серверная сессия отложена; `tests/security/test_browser_session.py`, `apps/web/src/lib/{session,account}.test.ts` | `sec10-backend-review-fixes` |
| F-26 | med | Production-nginx и dev-прокси не пропускали `/v1/auth/*`, `/v1/feedback`, `/v1/error-reports`: запрос падал в SPA (`405`), вход через край не работал | `apps/web/nginx.conf`, `apps/web/vite.config.ts` | closed: префиксы добавлены, список сверяется с маршрутами приложения (ADR-0119 §9); `tests/security/test_edge_proxy_paths.py` | `sec10-backend-review-fixes` |
| F-27 | med | `sweep` выбирал просроченные задания одним запросом и обновлял другим: heartbeat владельца между ними терялся, задание уходило второму узлу при живом первом | `services/src/ocrrag_services/jobs/pg.py` (`sweep`) | closed: выбор и блокировка одним `FOR UPDATE SKIP LOCKED` (ADR-0119 §6); `services/tests/test_jobs_pg_races.py` | `sec10-backend-review-fixes` |
| F-28 | med | Финал хода диалога писался дважды при одновременном закрытии (воркер и sweep): «проверить» и «записать» были разными операциями | `services/src/ocrrag_services/turn_endings.py`, `packages/session-jsonl`, `packages/session-pg` | closed: `SessionStore.append_unless` — проверка и запись под одной блокировкой (ADR-0119 §7); `services/tests/test_turn_endings.py`, тесты адаптеров | `sec10-backend-review-fixes` |
| F-30 | high | Задача хода лежала в одной очереди с ингестом: `GET /v1/jobs` отдавал вопрос вместе с его текстом в `targets`, а `POST /v1/jobs/{id}/cancel` под скоупом `ingest` останавливал чужой ответ в диалоге, который держателю `ingest` читать нечем | `apps/api/src/ocrrag_api/routes/jobs.py`, `services/src/ocrrag_services/jobs/registry.py` (`cancel`, `retry`), `services/src/ocrrag_services/jobs/unit_ops.py` (`_owned`) | closed: очередь — домен `ingest` (ADR-0120), `/v1/jobs*` не называет ход (`404` как неизвестный), список и SSE не содержат `ask`, стоп хода остаётся `POST /v1/ask/stop` со скоупом `ask`; `kind` в DTO — `IngestKind` (ADR-0121); `tests/security/test_jobs_domain_scope.py` | `j2-queue-is-ingest` |
| F-29 | med | Redaction логов чистил только строковые аргументы: исключение драйвера с DSN и паролем в тексте печаталось как есть, трейсбек — тоже | `apps/api/src/ocrrag_api/logging.py` | closed: фильтр чистит отрендеренное сообщение и трейсбек (ADR-0119 §8); `apps/api/tests/test_audit_redaction.py` | `sec10-backend-review-fixes` |

## 5. Контроли, которые уже работают (регрессии запрещены)

Их нельзя ломать правками «по ходу»: каждый — ответ на конкретный класс атак, и каждый
покрыт тестом. Если контроль мешает, это ADR, а не тихое удаление.

1. **Fail-closed guard.** `_guard` аутентифицирует всё, кроме `public_paths(...)`; новый роут
   закрыт по построению, а набор открытых путей зависит от режима: в `token` это только
   `/healthz` и `/readyz` (`app.py`: `PROBES`, `OPERATOR_PROBES`, `public_paths`).
2. **Отказ открытого сервера.** `AuthSettings.check_bind` не даёт `OCRAG_AUTH=off`
   связаться с non-loopback адресом (`auth.py:92-102`).
3. **Секреты не хранятся в открытом виде.** Токены и ключи — только SHA-256-дайджесты,
   сравнение константное по времени (`hmac.compare_digest`, `secrets.compare_digest`);
   секрет ключа показывается один раз при создании (`keys.py`, 32 байта энтропии).
   Ключи API поддерживают срок, отзыв, ротацию и `last_used_at` (`keys.py:64,113-126`).
4. **Последний админ защищён.** Снятие `keys:admin` у последнего владельца отклоняется;
   в PG-бэкенде — атомарно под advisory lock (`keys_pg.py`).
5. **Авторизация по scopes на уровне use case.** `Principal.require(...)` вызывается в
   `services`, а не в роутах: роут нельзя добавить в обход политики (`principal.py`,
   `policy.py`). `paths` в ingest доступен только локальному принципалу.
6. **403 без оракула.** Ответ «not allowed» не называет ни scope, ни subject; чужая сессия
   и чужое задание — 404, а не 403 (`journal.py`, `routes/jobs.py`).
7. **Приватная ФС.** `private_fs` создаёт файлы 0600 и каталоги 0700 с момента создания и
   заменяет атомарно (`apps/api/src/ocrrag_api/private_fs.py`).
8. **Граница загрузки.** Sniff сигнатур, лимит 64 МиБ (+ backstop 66m в nginx),
   content-addressing, `safe_name` (`packages/lib-storage/src/ocrrag_lib_storage/uploads.py`).
9. **Коннектор файлов не выходит за root.** `resolve().is_relative_to(root)` режет и `..`,
   и symlink-escape (`packages/plugin-connector-files/src/ocrrag_plugin_connector_files/files.py`).
   Составной `multi` границу не ослабляет: он срезает имя точки, а остаток uri проверяет
   вложенный коннектор по своему корню, так что точка не читает корень соседней
   (ADR-0089, `tests/test_multi_connector_files.py`).
10. **PDF ограничен до растеризации.** `MAX_PDF_PAGES=500`, масштаб режется до аллокации
    битмапа, лок pdfium на процесс (`packages/lib-pdf/src/ocrrag_lib_pdf/render.py`).
11. **Бюджет растеризации объявлен.** `MAX_IMAGE_PIXELS` и `open_image` в
    `packages/lib-storage/src/ocrrag_lib_storage/images.py`: отказ по заголовку,
    типизированная `ImageTooLarge` (422), глобальный порог Pillow выключен, чтобы вердикт
    был один. Прямой `Image.open` в прод-коде отсутствует.
12. **SQL параметризован везде.** Имена — `sql.Identifier`, значения — плейсхолдеры;
    конкатенации строк в запросах нет (`plugin-store-pgvector`, `keys_pg`, `jobs_pg`,
    `session-pg`). Postgres-пулы также задают `statement_timeout=120s`, `lock_timeout=5s`
    и `idle_in_transaction_session_timeout=60s`; object creation ограничено своей schema-role.
    `ocrrag_keys` не может читать `store.chunks` (негативный интеграционный тест sec3).
13. **Спека — `yaml.safe_load`**, интерполяции env нет: спека остаётся данными (`spec.py`).
14. **Веб не рендерит HTML модели.** `dangerouslySetInnerHTML` отсутствует, токены ходят
    заголовком, 401 сбрасывает токен (`apps/web/src/api/http.ts`).
15. **Целостность ответа.** `escape_structure` не даёт чанку подделать разметку промпта;
    цитата возможна только на реально показанный модели чанк; отказ предыдущей попытки
    подаётся как данные, а не как инструкция (`packages/lib-answer`).
16. **Инфраструктура образа.** non-root `ocrrag`, порты на loopback, `tokens.txt`
    read-only, секреты в `.gitignore`, в git секретов нет (`Dockerfile`, `docker-compose.yml`).
17. **Лимиты частоты по классам маршрутов** с ключом из проверенного принципала и
    bounded-памятью бакетов (`ratelimit.py`).
18. **Работа не отменяется закрытой вкладкой.** Ход диалога переживает обрыв потока:
    отключение — отписка, а не отмена (`routes/ask.py`, `_follow`). Остановить ход может
    только владелец диалога явным `POST /v1/ask/stop`; второй вопрос не обгоняет первый
    (`409 TurnRunning`), подписка на чужой ход — 404 без оракула (F-21, ADR-0117).

## 6. Базовые правила для нового кода

Проверяет не ревьюер, а гейт: `make check` + `security`-джоба CI (`sec5-supply-chain`) +
негативные тесты из `sec9-security-process`.

1. Новый роут закрыт. В `PUBLIC_PATHS` добавляется только проба, и только с ADR.
2. Проверка права — в use case (`Principal.require`), не в обработчике HTTP.
3. Новый scope — в `policy.py` вместе с тестом «без scope = 403, с чужим ресурсом = 404».
4. Недоверенные байты: известен размер до чтения, лимит объявлен, поток на диск, а не в
   память; растеризация — только после явной границы пикселей.
5. Секрет не попадает ни в лог, ни в трейс, ни в ответ, ни в спеку, ни в git.
6. SQL: `sql.Identifier` для имён, плейсхолдеры для значений. Строковых склеек нет.
7. Путь к файлу — из конфигурации или из проверенного root; никогда из ввода пользователя.
8. Ошибка наружу — типизированной (`ocrrag_core.errors`) и без внутренностей стека.
9. Изменение, которое расширяет поверхность доверия (новый публичный путь, новый scope,
   новый плагин, новая колонка с секретом), сопровождается правкой этого документа и
   негативным тестом.
10. Миграция схемы — expand-only (ADR-0073 §10); ломать существующие строки нельзя без
    плана backfill в таске.

## 7. Definition of Done для безопасности

Деплой считается готовым к публичному доступу, когда одновременно:

- в реестре нет `open` находок severity `crit` и `high`;
- каждая закрытая находка имеет негативный тест, который падает при откате правки
  (сквозной перечень — §4 реестра находок и таски `sec*`);
- `security`-джоба CI зелёная: `pip-audit`, `npm audit`, `bandit`, `semgrep`, `trivy fs`,
  `trivy image`, `gitleaks` — без critical/high либо с явным waiver в таске;
- все образы в compose закреплены по digest;
- модель угроз (разделы 1–3) соответствует фактической топологии, расхождение = новый ADR;
- проведён внешний пентест границы T1–T2, критичные находки закрыты;
- операторская документация (`docs/multi-node.md`, `.env.example`) не предлагает
  небезопасных значений по умолчанию.

Для внутреннего single-tenant деплоя за TLS-терминатором обязательны пункты 1–4 и 6–7;
пентест и тенантность (F-08) — при выходе за границу одной команды.

## 8. Остаточные риски (не закрываются кодом)

1. **Нативные парсеры недоверенных байтов.** pdfium и paddle — C/C++; память-безопасность
   не гарантируется. Мера — изоляция (воркер, лимиты, песочница), а не правка кода.
2. **Prompt-инъекция.** Документ в индексе может пытаться управлять ответом. Полностью
   устраняется только отказом от недоверенного корпуса. Меры — снижение влияния: изоляция
   разметки, read-only инструменты, бюджеты, карантин подозрительных документов,
   цитируемость только показанного.
3. **Оператор.** Слабый пароль БД, `tokens.txt` в общем каталоге, публикация порта,
   отключённый TLS — код обязан отказывать (fail-closed), но не может заставить.
4. **Внешний LLM-провайдер.** При `base_url` вне деплоя corpus покидает периметр; это
   договорная, а не техническая мера.
5. **Доступность.** Отказ Postgres или модельного сервера = отказ сервиса (ADR-0073:
   pgvector — единственная точка отказа). HA — отдельный ADR.

## Пакетные операции документов

`POST /v1/documents/batch` и `/v1/documents/uploads` требуют scope `ingest` и
подчиняются общему лимиту тела. Пакет ограничен 200 элементами; загрузка также ограничена
общим размером HTTP-тела и лимитом каждого файла. Операции best-effort, не атомарны;
ошибки видны только владельцу задания. Пакет загрузок учитывается как один запрос в
счётчике uploads (как и существующий ingest источников), а не как число файлов.

## Документы и исходные файлы

HTML извлекается как текст и структура без исполнения скриптов; изображения, скрипты и
другие неподдержанные элементы могут отбрасываться. Архивы офисных документов проверяются
на ограничения размера перед разбором. Исходный HTML и офисные файлы не отдаются через
маршрут просмотра raw; это не заменяет изоляцию и лимиты при обработке недоверенных файлов.

## OCR quality admission

Явный `hybrid.status` / `hybrid.page.N.status`, отличный от `accepted`, блокирует новую
индексацию до chunking/embedding/store replacement (ADR-0093). Проверка действует также
на reindex и region/page OCR. `hybrid.*` не переносится как пользовательский тег; metadata
editing не может подделать или стереть диагностику. Ошибка не содержит распознанного
текста или произвольных значений attrs. Негативные проверки:
`packages/core/tests/test_ocr_quality_gate.py`. Это контроль качества, не доказательство
достоверности документа: немаркированные старые движки поддерживаются, ранее записанный
индекс не очищается автоматически. Отдельной очереди карантина и права approve пока нет.

## Обращения в Службу качества (`/v1/quality-tickets`)

Создание обращения (`POST /v1/quality-tickets` и автоматическая эскалация при
`decision == "escalate"`) требует scope `ask`. Чтение карточки (`GET /v1/quality-tickets/{id}`)
разрешено инициатору со scope `ask` (только для собственных обращений `created_by == subject`;
чужой идентификатор отвечает `404` без раскрытия существования) либо специалисту со scope
`feedback:read`. Полный диалог обращения (`GET /v1/quality-tickets/{id}/dialogue`) читается
с теми же правами, что и карточка, и только на чтение: специалист видит разговор через
обращение, а сама сессия остаётся владельцу (`GET /v1/sessions/{id}` и ход в ней чужому
субъекту — `403/404`); ссылка из Службы качества больше не открывает чат с полем ввода, где
специалист мог писать от имени сотрудника. Просмотр очереди (`GET /v1/quality-tickets`) и выгрузка SFT-датасета
(`GET /v1/quality-tickets/export-sft`) требуют `feedback:read`. Публикация ответа специалиста
в базу знаний (`POST /v1/quality-tickets/{id}/resolve`) требует одновременно `feedback:read`
и `ingest`, учитывается лимитером в классе `ingest`, а все файлы хранилища обращений,
исходящих писем и разъяснений создаются атомарно с правами `0600` (`0700` на директории) через
`ocrrag_lib_fsutil`. Негативные проверки: `tests/security/test_quality_tickets_authz.py`.

