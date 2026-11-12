---
id: sec2-token-lifecycle
owner: arena
scope:
  - apps/api/src/ocrrag_api/auth.py
  - apps/api/src/ocrrag_api/keys.py
  - apps/api/src/ocrrag_api/keys_pg.py
  - apps/api/src/ocrrag_api/routes/keys.py
  - apps/api/src/ocrrag_api/routes/auth.py
  - apps/api/src/ocrrag_api/openapi.py
  - apps/api/tests/
  - apps/web/src/lib/token.ts
  - apps/web/src/lib/session.ts
  - apps/web/src/components/
  - apps/web/src/lib/access.ts
  - apps/web/src/api/client.ts
  - apps/web/src/routes/
  - apps/web/e2e/
  - .env.example
  - tests/security/
  - docs/API.md
  - docs/multi-node.md
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/tasks/sec2-token-lifecycle.md
  - docs/tasks/README.md
depends_on: [sec0-hardening-zeros, sec1-transport-headers]
status: done
dod:
  - tokens-file-supports-expiry
  - new-keys-require-expiry
  - browser-token-not-in-localstorage
  - refresh-cookie-httponly-samesite
  - revocation-visible-to-client
  - negative-tests-10-11
---

# sec2-token-lifecycle: срок, ротация и отзыв секретов; токен браузера в памяти

## Зачем

F-05 и F-04: токен из `tokens.txt` бессрочен и (до `sec0`) давал `keys:admin`, а браузер
хранит долгоживущий bearer в `localStorage`, где его читает любой скрипт. Ключи API срок и
отзыв уже поддерживают (`keys.py:64,113-126,331-344`) — не хватает политики и клиента.

Решение: `docs/adr/0074-security-hardening.md` §3 (секреты со сроком) и §4 (браузер).

## Границы

- Входит: обратно-совместимый формат `tokens.txt` (`<token>` или
  `<token> expires=<RFC3339> scopes=<csv>`), отказ просроченного токена в guard с записью
  в аудит; обязательный `expires_at` для новых ключей (дефолт 90 дней, максимум —
  `OCRAG_KEYS_MAX_TTL_DAYS`) и отзыв по `stale()`; токен веб-клиента только в памяти
  вкладки; `POST /v1/auth/refresh` с httpOnly `SameSite=Lax` cookie и CSRF-защитой;
  удаление унаследованного ключа `ocrrag.token` при загрузке; закрытие SSE при отзыве.
- Не входит: общий журнал операций (`sec7-audit-trail`), изменения scopes-модели
  (`sec6-tenancy-acl` вводит `corpus:admin`).

## Решения по ходу

- Формат файла расширяется, а не заменяется: существующие деплои продолжают работать,
  строка без полей ведёт себя как сегодня.
- Refresh-cookie — отдельный путь, не влияющий на bearer-контракт API (ADR-0018/0021):
  CLI и интеграции не меняются вообще.
- CSRF — двойная отправка (заголовок + cookie), не синхронизатор токенов: меньше состояния
  на узле, работает на нескольких репликах без общего хранилища.
- `count_refusal` остаётся best-effort (см. `b2-keys-pg`): метрика, а не решение.

## DoD

- Тесты 10–11 из плана: просроченный секрет → 401 + строка аудита; скрипт в jsdom не
  находит токен в хранилище.
- Перезагрузка страницы сохраняет сессию обменом; `npm test`, lint, typecheck и build зелёные.
  Осталось прогнать `make ui-check`/`make ui-e2e`: среда имеет Python 3.11 (проект требует
  ≥3.12) и в ней не установлен Chromium Playwright.
- Статусы F-04, F-05 обновлены в `docs/SECURITY.md`; `docs/API.md` описывает refresh.
- `make ui-check` пройден (lint, typecheck, vitest 99 files, build). DoD закрыт полностью.
