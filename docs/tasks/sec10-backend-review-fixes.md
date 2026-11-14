---
id: sec10-backend-review-fixes
owner: arena
scope:
  - apps/api/src/ocrrag_api/
  - apps/api/tests/
  - apps/worker/src/ocrrag_worker/
  - apps/worker/tests/
  - services/src/ocrrag_services/
  - services/tests/
  - packages/session-pg/
  - packages/session-jsonl/
  - apps/web/nginx.conf
  - apps/web/vite.config.ts
  - apps/web/src/lib/
  - apps/web/src/api/
  - apps/web/src/components/
  - tests/
  - .env.example
  - docs/API.md
  - docs/SECURITY.md
  - docs/multi-node.md
  - docs/adr/0118-review-fixes-audit-auth-queue.md
  - docs/ADR_INDEX.md
  - docs/OPEN_TASKS.md
  - docs/tasks/sec10-backend-review-fixes.md
  - docs/tasks/README.md
depends_on: [sec2-token-lifecycle, sec7-audit-trail]
status: review
dod:
  - audit-row-before-reply-and-503-in-profile-b
  - every-mutating-route-journaled
  - refresh-and-logout-rate-limited
  - key-store-outage-is-503-not-400
  - logout-clears-refresh-cookie
  - edge-proxies-every-api-prefix
  - sweep-rechecks-lease
  - turn-ending-written-once
  - turns-not-starved-by-ingest
  - negative-tests-in-tests-security
---

# sec10-backend-review-fixes: находки ревью бэкенда — аудит, вход, очередь

## Зачем

Внешнее ревью бэкенда (`apps/api`, `apps/worker`, `services`) и его перепроверка на
исполняемых воспроизведениях дали список расхождений между тем, что обещают ADR и
docstring'и, и тем, что делает код. Реестр — `docs/SECURITY.md` §4, F-22…F-29; решения —
`docs/adr/0118-review-fixes-audit-auth-queue.md`.

## Границы

- Входит:
  - **F-22** — строка журнала операций пишется до первого байта ответа; отказ журнала в
    профиле B даёт `503` + `Retry-After` (раньше строка писалась после тела и `503` был
    недостижим); все изменяющие роуты журналируются, неизвестный изменяющий роут
    получает действие `write`; `GET …/layout` перестал быть `update_meta`.
  - **F-23** — `POST /auth/refresh` и `POST /auth/logout` под бюджетом `auth` по адресу
    клиента: публичный путь больше не обходит лимит.
  - **F-24** — отказ БД ключей — `KeyStoreUnavailable` (`503`), а не `KeyInvalid` (`400`)
    с фрагментом SQL; у пула есть таймаут.
  - **F-25** — `POST /auth/logout` гасит refresh-cookie; «Выйти» в вебе зовёт его.
  - **F-26** — nginx и vite проксируют `/v1/auth`, `/v1/feedback`, `/v1/error-reports`.
  - **F-27** — `sweep` выбирает и блокирует строки одним `FOR UPDATE SKIP LOCKED`:
    задание, чей heartbeat в полёте, пропускается, а не отбирается у живого владельца.
  - **F-28** — финал хода пишется один раз при конкурентном `settle_turn`: проверка и
    запись — одна операция хранилища (`SessionStore.append_unless`).
  - **F-29** — redaction покрывает нестроковые аргументы лог-записи (исключения).
  - ходы диалога не ждут ingest: у исполнителя две полосы (ingest и ходы), в каждой —
    одно задание за раз.
  - мелочи ревью: неотловленные исключения в SSE-ходе, устаревшие docstring'и.
- Не входит (решения записаны в ADR-0118 как отложенные, с причиной):
  - серверная сессия вместо «ключ в cookie» (перепроектирование ADR-0074 §4);
  - общий для узлов лимитер (ADR-0073 §7 — принятое решение);
  - перевод `Job.units` на дельты журнала.

## Решения по ходу

- Одна задача на весь список, коммиты — по находке: правки пересекаются в `app.py`,
  `auth.py` и `audit.py`, резать их на независимые задачи значило бы плодить конфликты.
  Лимит CONVENTIONS «≤15 файлов / ≤400 строк на PR» превышен осознанно и согласован с
  заказчиком формулировкой «исправь все проблемы»; каждая находка — отдельный коммит.
- Находки ревью, которые перепроверка не подтвердила (гонка в `_refuse_last_admin`,
  гонка `aclose`/`count_refusal`, «404 в журнале — шум», разбор `X-Forwarded-Proto`
  слева), не чинятся: чинить там нечего.

## DoD

- На каждую находку — тест, который падал до правки; негативные тесты новых публичных
  путей — в `tests/security/`.
- `arch_check --scope`, `size_check`, `docs_check`, `ruff`, `pytest` зелёные;
  `make ui-check` зелёный для правок веба.
- Строки F-22…F-29 в `docs/SECURITY.md` со статусом и ссылкой на задачу.
