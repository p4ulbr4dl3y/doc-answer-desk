---
id: s1-api-ui-surface
owner: session-1
scope:
  - apps/api/**
  - services/**
  - packages/session-jsonl/**
  - docs/tasks/s1-api-ui-surface.md
  - docs/tasks/contract-store-source-and-chunks.md
  - docs/adr/0028-ui-surface.md
depends_on: [s1-api-hygiene, s1-api-sessions]
status: done
dod:
  - sources-endpoint
  - documents-pagination
  - caller-scopes
  - session-id-contract
  - api-tests
  - contract-gaps-recorded
  - make-check-green
---

# s1-api-ui-surface: чего не хватало браузеру

## Цель
Довести HTTP-поверхность до состояния, в котором её можно нарисовать без обходных
путей: клиент видит, что можно проиндексировать, листает корпус, знает свои scope и
может выдать корректный id сессии. Решение - ADR-0028.

## Границы
- `apps/api/`: `GET /sources`, `GET /me`, `limit`/`after` у `GET /documents`, pattern у
  `session` и `/sessions/{session_id}`.
- `services/`: `DocumentPage`, `PipelineService.document_page`, `DEFAULT_PAGE_SIZE` и
  `MAX_PAGE_SIZE` переезжают из `sessions.py` в `service.py` (одна политика страниц).
- `packages/session-jsonl/`: `SESSION_ID_PATTERN` публикуется как контракт.
- Не входит: раздача статики, cookie-аутентификация, стриминг, отмена ingest,
  `source` у документа и чтение чанка по id - это контракт стора, отдельный таск
  `contract-store-source-and-chunks` (сделан в ADR-0029, `store@3`).

## Решения
- **`/sources` под scope `ingest`.** `PipelineService.sources` уже существовал, но
  наружу не отдавался: браузер не может перечислить серверную файловую систему, а
  `sources` в `POST /ingest` - это namespace коннектора, который клиенту неизвестен.
- **Курсор - `document_id`, не offset.** Как у сессий (`before=<session_id>`):
  документ, добавленный между двумя запросами, не сдвигает элемент через границу
  страницы. Неизвестный курсор - `400 ConfigError`, а не молчаливый сброс.
- **`total` в ответе.** Документов в локальном корпусе сотни, а не миллионы: один
  `document_stats` и так читается целиком, поэтому «1-50 из 320» не стоит второго
  запроса.
- **`/me` без subject.** Клиенту нужны `kind` и `scopes`, чтобы не рисовать кнопку,
  которая вернёт `403`. Subject токена - префикс SHA-256, и наружу он не идёт.
- **Id сессии - проводной контракт.** Его придумывает клиент, поэтому правило
  (`SESSION_ID_PATTERN`) публикуется и в теле `/ask`, и в пути `/sessions/{id}`.
  Раньше кривой id доходил до журнала и возвращался `500`. В схеме это тип `SessionId`
  (`Annotated[str, Field(pattern=...)]`), а не `str | None`: генератор клиента видит
  `pattern`, а не «строка или null» без ограничений.
- **Пустых сессий не создаём.** `POST /sessions` не нужен: id минтит клиент, журнал
  появляется с первым вопросом, список не засоряется болванками.

## DoD
| DoD | Где |
|---|---|
| `sources-endpoint` | `sources` в `apps/api/src/ocrrag_api/app.py`, `SourcesResponse`, `test_sources_lists_what_the_connector_can_ingest` |
| `documents-pagination` | `PipelineService.document_page`, `DocumentPage`, `test_documents_paginate_with_a_keyset_cursor`, `test_document_paging_inputs_are_validated` |
| `caller-scopes` | `me`, `MeResponse`, `test_me_reports_the_actions_the_caller_may_take`, `test_missing_scope_is_403_not_401` |
| `session-id-contract` | `SESSION_ID_PATTERN` в `session-jsonl`, `SessionId`/`AskRequest.session`, `recorded_session`, `test_a_malformed_session_id_is_a_validation_error` |
| `api-tests` | `apps/api/tests/test_api.py`, `apps/api/tests/test_auth.py` |
| `contract-gaps-recorded` | `docs/tasks/contract-store-source-and-chunks.md` (closed by ADR-0029), ADR-0028 |
| `make-check-green` | `make check` |
