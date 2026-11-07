---
id: sec0-hardening-zeros
owner: arena
scope:
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/auth.py
  - apps/api/src/ocrrag_api/ratelimit.py
  - apps/api/src/ocrrag_api/keys_backend.py
  - apps/api/src/ocrrag_api/jobs_backend.py
  - apps/api/src/ocrrag_api/routes/health.py
  - apps/api/tests/
  - packages/lib-pdf/src/ocrrag_lib_pdf/render.py
  - packages/plugin-ocr-paddle/src/ocrrag_plugin_ocr_paddle/backend.py
  - packages/plugin-ocr-paddle/src/ocrrag_plugin_ocr_paddle/raster.py
  - services/src/ocrrag_services/regions.py
  - services/src/ocrrag_services/use_cases/pages.py
  - services/tests/
  - configs/pipeline/production.yaml.example
  - docker-compose.yml
  - compose.multi.yaml
  - Dockerfile
  - apps/web/Dockerfile
  - .env.example
  - tests/security/
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/multi-node.md
  - docs/tasks/sec0-hardening-zeros.md
  - docs/tasks/README.md
status: doing
dod:
  - db-password-fail-closed
  - images-pinned-by-digest
  - auth-failure-throttled-by-ip
  - image-pixels-capped
  - info-requires-auth
  - default-scopes-without-keys-admin
  - negative-tests-1-6
---

# sec0-hardening-zeros: ноль-дней аудита

## Зачем

Шесть находок (`docs/SECURITY.md`: F-01, F-05, F-06, F-07, F-10 и digest-часть F-16)
закрываются правками конфигов, guard'а и одной константы. Это самый дешёвый день из всего
плана `docs/plans/security.md` и самый результативный: три из шести — crit/high
(F-01, F-05, digest-часть F-16).

Решение: `docs/adr/0074-security-hardening.md` §2 (fail-closed), §5 (лимит до
аутентификации), §7 (digest-пины).

## Границы

- Входит: отказ старта на дефолтном пароле Postgres при non-loopback bind
  (`OCRAG_ALLOW_INSECURE_DB_PASSWORD=1` — явный dev-override); digest-пины всех образов в
  `docker-compose.yml`, `compose.multi.yaml`, `Dockerfile`, `apps/web/Dockerfile`; бакет
  «неудачная аутентификация по peer IP» в `_guard` до вызова authenticator;
  `Image.MAX_IMAGE_PIXELS` единой константой во всех точках входа + `draft()` до `convert`;
  `/info` уходит из `PUBLIC_PATHS` (`OCRAG_PUBLIC_INFO=1` — override);
  `DEFAULT_SCOPES` без `keys:admin`.
- Не входит: TLS и заголовки края (`sec1-transport-headers`), роли БД (`sec3-db-boundary`),
  срок и ротация токенов (`sec2-token-lifecycle`), тенантность (`sec6-tenancy-acl`).

## Решения по ходу

- Проверка пароля живёт в `apps/api` (а не в плагине стора): плагин получает DSN из спеки
  как данные (ADR-0056), а решение «деплой публичный или dev» принимает адаптер, который
  знает bind-адрес.
- Список отвергаемых паролей — константа (`ocrrag`, `postgres`, пустой, равный
  `POSTGRES_USER`), не эвристика сложности: цель — поймать копию `.env.example`, а не
  воспитывать оператора.
- IP-бакет использует существующий `RateLimiter` и новый класс `auth`; память остаётся
  bounded (`max_buckets`), кластерного счётчика нет (ADR-0073 §7).
- `/info` закрывается, а не урезается: внешний мониторинг использует `/healthz`,
  оператор — аутентифицированный `/info`. Урезание содержимого осталось альтернативой.
- Тесты 1–6 из `docs/plans/security.md` → «Негативные тесты» живут в `tests/security/`
  (герметичные, без docker); digest-пины проверяются парсингом YAML в тесте, а не глазами.

## Сделано / осталось

Сделано (в ветке): 0.1 `dsn_policy.py` + вызов в `create_app` + `apps/api/tests/test_dsn_policy.py`;
0.3 `RouteClass.auth`, `public_client_ip`, `_charge_failed_auth` + тесты в
`apps/api/tests/test_rate_limit.py`; 0.4 `MAX_IMAGE_PIXELS`/`open_image`/`ImageTooLarge` в
`ocrrag-lib-storage` + `packages/lib-storage/tests/test_images.py`, все шесть точек
декодирования переведены на `open_image`; 0.5 `/info` только в `off`-режиме, `/readyz` без
namespace; 0.6 `DEFAULT_SCOPES` без `keys:admin`. Негативные тесты 1, 3, 4, 5, 6 — в дереве,
`tests/security/test_http_defaults.py` покрывает 5 и 6.

Осталось: 0.2 — `scripts/pin_image_digests.py` написан и проверен на `--list`/`--check`, но
реестры (docker.io, ghcr.io) недоступны из среды разработки, поэтому digest'ы не проставлены;
`tests/test_deploy_images.py` держит xfail-ратчет. Прогнать скрипт на хосте с доступом к
реестрам и снять маркер. Негативный тест 2 (compose содержит `@sha256:`) — тот же ратчет.

Не проверено в среде разработки: `make check` и `make test` требуют Python 3.12, которого
здесь нет (в `packages/core/src/ocrrag_core/tracing.py` — PEP-695 `type`-алиас). Прогнать
`uv lock` (в lock внесены три записи о зависимостях вручную: `ocrrag-lib-storage` + pillow,
`ocrrag-lib-pdf` + `ocrrag-lib-storage`, `ocrrag-plugin-ocr-paddle` + `ocrrag-lib-storage`).

## DoD

- `make check` зелёный; интеграционные тесты проходят с `OCRAG_ALLOW_INSECURE_DB_PASSWORD=1`.
- Шесть негативных тестов падают при откате каждой из шести правок.
- Статусы F-01, F-05, F-06, F-07, F-10 обновлены в `docs/SECURITY.md`; строка дорожки 0 —
  в `docs/plans/security.md`.
