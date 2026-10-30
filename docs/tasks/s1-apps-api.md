---
id: s1-apps-api
owner: session-1
scope:
  - apps/api/**
  - services/**
  - tests/e2e/**
  - docs/tasks/s1-apps-api.md
  - docs/adr/0015-http-api.md
  - docs/ARCHITECTURE.md
  - pyproject.toml
  - uv.lock
depends_on: [s1-cli-services-e2e, s1-core-corpus-discovery]
status: doing
dod:
  - litestar-adapter
  - async-ingest-jobs
  - ask-and-sessions
  - error-mapping
  - api-e2e
  - arch-covers-api
  - make-check-green
---

# s1-apps-api: HTTP-адаптер поверх services

## Цель
Дать пайплайну сетевой вход, не заводя второй composition root и не протаскивая плагины в
приложение. Решение и ограничения - ADR-0015.

## Границы
- `apps/api/` - пакет `ocrrag-api`, entry point `ocrrag-api`. Зависимости: `litestar`,
  `uvicorn`, `pydantic`; `ocrrag-core` и `ocrrag-services` только через их публичный API.
- `services/` получает `sources()`/`ingest_source()` и `ChatService.attach(...)`, чтобы
  приложение строило use cases на одном пайплайне без доступа к `Pipeline`.
- `tests/e2e/` получает HTTP-walking-skeleton на тех же референсных плагинах.
- Аутентификация, стриминг, персистентная очередь и переезд сессий в Postgres не входят.

## Решения
- **Один пайплайн на процесс.** `create_app` строит `PipelineService` в lifespan; тесты
  инжектят `Registry`, продакшен грузит entry points. Второго composition root нет.
- **Задачи in-process.** anyio task group + лок: OCR-задачи выполняются последовательно,
  прогресс виден через `total`/`processed`, падение задачи не роняет сервер.
- **HTTP не знает журнала.** `GET /sessions` и `session` в `ask` идут через
  `ChatService`; `ocrrag_session_jsonl` в `apps/api` не импортируется (ARCH018).
- **Ошибки - один формат.** `OcrRagError` -> 400/422/503, неизвестная задача -> 404;
  ответ `{error: {code, message}}`, без стектрейсов.
- **Слои проверяются.** `apps` в import-linter теперь два пакета и не могут импортировать
  друг друга; `apps/api` входит в pyright.
- **Health без плагинов.** `/healthz` не строит пайплайн, `/readyz` проверяет факт сборки.

## DoD
| DoD | Где |
|---|---|
| `litestar-adapter` | `apps/api/src/ocrrag_api/app.py`: `create_app`, lifespan, routes |
| `async-ingest-jobs` | `apps/api/src/ocrrag_api/jobs.py`: очередь, прогресс, провал задачи |
| `ask-and-sessions` | `POST /ask`, `GET /sessions` через `ChatService`/`list_sessions` |
| `error-mapping` | `_ocrrag_error`/`_not_found`, тесты на 400/404 |
| `api-e2e` | `tests/e2e/test_api_skeleton.py`: ingest job -> ask -> цитата |
| `arch-covers-api` | `pyproject.toml`: layers + apps independence; `make arch` |
| `make-check-green` | `make check`, `make e2e`, `make docs-check` |
