---
id: s1-api-hygiene
owner: session-1
scope:
  - apps/api/**
  - services/**
  - docs/tasks/s1-api-hygiene.md
  - docs/adr/0023-http-surface-hygiene.md
depends_on: [s1-api-search-v2]
status: done
dod:
  - error-envelope
  - filter-cap
  - job-enum
  - readyz-503
  - request-id
  - retry-after
  - make-check-green
---

# s1-api-hygiene: один конверт ошибок и границы на каждом входе

## Цель
Убрать расхождения контракта, найденные при проверке всех роутов: валидация не должна
отдавать чужой формат, ни один список не должен быть неограниченным, состояния должны
быть типизированы, а транспорт - наблюдаемым. Решения - ADR-0023.

## Границы
- `services/` получает `MAX_FILTER_DOCUMENTS` и `check_filter`, который вызывается в
  `search`, `ask` и `ChatService.ask` до создания сессии и записи в журнал.
- `apps/api/` получает handler `ValidationException`, `max_length` на `document_ids`,
  `JobState` в схемах, `503` на `/readyz`, ASGI-middleware для `X-Request-ID` и
  `Retry-After` на доменных `503`.
- Функциональность T1/T2/T4 (документы, содержимое сессий, паритет `ask`) не входит.
- `/info` остаётся публичным: это решение ADR-0021, менять его здесь не будем.

## Решения
- **Один конверт.** `ValidationError` выглядит как доменная ошибка:
  `{"error": {"code", "message", "fields"}}`, без `status_code`/`detail`/`extra`.
- **Граница в двух местах.** Схема даёт `400 ValidationError` на HTTP и показывает
  предел в OpenAPI; `check_filter` защищает CLI и внутренние вызовы. Одна политика,
  две точки входа.
- **Enum на проводе.** JSON остаётся строковым, но OpenAPI перечисляет значения.
- **Middleware, не hook.** `after_request` не видит запрос и не срабатывает для
  ответов exception-хендлеров; ASGI-middleware покрывает все ответы.
- **Совет по повтору в адаптере.** `Retry-After` - транспортная деталь, ядро о ней не
  знает.

## DoD
| DoD | Где |
|---|---|
| `error-envelope` | `_validation_error` в `apps/api/src/ocrrag_api/app.py`, `test_validation_failures_use_the_domain_envelope` |
| `filter-cap` | `MAX_FILTER_DOCUMENTS`, `check_filter`, `test_document_filter_is_bounded`, `test_an_oversized_filter_does_not_create_a_session` |
| `job-enum` | `JobState` в `apps/api/src/ocrrag_api/schemas.py`, `test_job_state_is_an_enum_on_the_wire` |
| `readyz-503` | `readyz` в `app.py`, `test_readyz_is_503_until_the_pipeline_is_open` |
| `request-id` | `request_id_middleware`, `test_a_request_id_is_echoed_or_minted` |
| `retry-after` | `RETRY_AFTER_S` в `_ocrrag_error`, `test_a_transient_failure_asks_the_client_to_retry` |
| `make-check-green` | `make check`, `make e2e` |
