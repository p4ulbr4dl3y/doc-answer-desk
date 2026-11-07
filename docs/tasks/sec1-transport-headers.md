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
  - configs/pipeline/production.yaml.example
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/edge.py
  - apps/api/src/ocrrag_api/ratelimit.py
  - apps/api/src/ocrrag_api/__init__.py
  - apps/api/src/ocrrag_api/middleware.py
  - apps/api/tests/
  - tests/security/
  - docs/API.md
  - docs/multi-node.md
  - docs/plans/security.md
  - docs/SECURITY.md
  - docs/tasks/sec1-transport-headers.md
  - docs/tasks/README.md
depends_on: [sec0-hardening-zeros]
status: done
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

- Профиль `tls` выключен по умолчанию: включение — `docker compose --profile tls`; для
  публичного сертификата задаются `OCRAG_SITE_ADDRESS` и bind/listener адрес в env.
- В `script-src` нет `unsafe-inline`: SHA-256 хэш разрешает единственный inline
  bootstrap-скрипт в `index.html`; тест вычисляет хэш исходника. Vite копирует его
  verbatim в `dist/index.html`. `style-src-attr 'unsafe-inline'` оставлен только для
  динамических React style attributes; inline `<style>`-блоки не разрешаются.
- Caddy поднимается только в профиле `tls`; по умолчанию хостовые порты привязаны к
  loopback. Для публичного ACME нужен домен и `OCRAG_TLS_BIND=0.0.0.0`.
- Модельный ключ: одинаковое выбранное значение в `.env` (`OCRAG_MODELS_API_KEY`) и
  литеральном `api_key` в каждой из четырёх стадий спеки; формат спеки не раскрывает env.
- Fail-closed: token-режим на non-loopback без `OCRAG_TRUSTED_PROXIES` отказывает;
  forwarded metadata не принимаются от неназванного peer.
- Плагины уже умеют `api_key`; секрет модели дублируется в спеки намеренно, поскольку
  формат pipeline не интерполирует env.

## Сделано / проверка

- [x] `EdgeSettings` разбирает IP/CIDR, ограничивает XFF/XFP доверенными peer и отказывает
  стартом token-режим на non-loopback без списка доверия; предупреждение о приватном
  неназванном peer логируется один раз.
- [x] Caddy HTTPS-профиль opt-in, HSTS только через TLS; Compose-модели изолированы в
  `internal` сети, четыре llama-server принимают `--api-key`.
- [x] CSP hash-проверка, security headers, request/connection limits; smoke-инструкция и
  эксплуатационные ограничения описаны в `docs/multi-node.md`.
- [x] Негативные тесты покрывают доверие к proxy, CSP/header policy и конфигурацию моделей.
- [x] `ruff format`/`ruff check`, YAML parsing и web production build проходят.
- [ ] Интеграционный `pytest` (Python >=3.12) и `docker compose --profile tls up` не
  выполнялись в этой среде; выполнить в CI/на хосте с Docker перед production rollout.

`make check`/`make ui-check` здесь не запускались целиком; см. примечание выше и результаты
сборки web в PR description. Локальный запуск без `tls` сохраняет прежние loopback-порты.
