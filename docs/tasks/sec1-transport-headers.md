---
id: sec1-transport-headers
owner: arena
scope:
  - apps/web/nginx.conf
  - apps/web/Dockerfile
  - apps/web/index.html
  - deploy/
  - docker-compose.yml
  - compose.multi.yaml
  - .env.example
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/middleware.py
  - apps/api/tests/
  - tests/security/
  - docs/multi-node.md
  - docs/plans/security.md
  - docs/SECURITY.md
  - docs/tasks/sec1-transport-headers.md
  - docs/tasks/README.md
depends_on: [sec0-hardening-zeros]
status: planned
dod:
  - tls-in-stack-with-profile
  - trusted-proxies-cidr-only
  - csp-and-frame-ancestors-served
  - hsts-and-security-headers
  - edge-limit-req
  - model-servers-authenticated
  - negative-tests-7-9
---

# sec1-transport-headers: TLS, доверенные прокси, заголовки края, модельные серверы

## Зачем

F-03, F-04 (часть), F-06 (внешний слой), F-15: сегодня стек отдаёт HTTP на loopback,
заголовков безопасности нет ни в nginx, ни в API, `X-Forwarded-*` принимаются от любого,
кто подключился, а llama-server отвечает без ключа всем в compose-сети.

Решение: `docs/adr/0074-security-hardening.md` §2 (доверенные прокси), §4 (транспорт и
заголовки), §5 (внешний край по лимитам).

## Границы

- Входит: сервис `edge` (Caddy `auto_https` или nginx + сертификаты из env) под профилем
  `tls`; `OCRAG_TRUSTED_PROXIES=<cidr>` с учётом `X-Forwarded-*` только из этих сетей;
  полный набор заголовков в `apps/web/nginx.conf` и у терминатора (CSP, HSTS,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`,
  `X-Content-Type-Options`); `limit_req`/`limit_conn` на крае; `--api-key` у всех
  llama-server и передача ключа плагинами; внутренняя сеть compose для моделей без
  публикации портов.
- Не входит: перенос токена браузера из `localStorage` (`sec2-token-lifecycle`), лимит
  загрузки и воркер разбора (`sec4-untrusted-input`).

## Решения по ходу

- Профиль `tls` выключен по умолчанию: локальный запуск не обязан иметь домен и
  сертификат. Включение — одна переменная в `.env`.
- CSP собирается без `unsafe-inline` для скриптов: либо nonce, внедряемый `envsubst` при
  старте контейнера, либо хэши Vite-бандла на build-шаге. Выбор фиксируется здесь и
  проверяется тестом на реальный ответ края.
- Fail-closed: в профиле B (`docs/SECURITY.md` §7) старт на non-loopback без
  `OCRAG_TRUSTED_PROXIES` отказывает — иначе peer IP подделывается и лимит из
  `sec0-hardening-zeros` теряет смысл.
- Ключ модельного сервера — из env, а не из спеки: спека остаётся данными без секретов.

## DoD

- Тесты 7–9 из плана; смоук `docker compose --profile tls up` + `curl -vk` описан в
  `docs/multi-node.md`.
- `make check` и `make ui-check` зелёные; локальный запуск без профиля `tls` не изменился.
- Статусы F-03, F-06, F-15 обновлены в `docs/SECURITY.md`.
