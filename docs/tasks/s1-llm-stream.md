---
id: s1-llm-stream
owner: session-1
scope:
  - packages/lib-llm/src/ocrrag_lib_llm/client.py
  - packages/lib-llm/src/ocrrag_lib_llm/__init__.py
  - packages/lib-llm/tests/
  - docs/tasks/s1-llm-stream.md
depends_on: [s1-web-transport-adr]
status: done
dod:
  - stream-method
  - fake-sse-tests
  - mid-stream-error
  - no-new-dependency
---

# s1-llm-stream: поток токенов на транспортном уровне

## Зачем

`ChatClient` умеет только `complete` (`packages/lib-llm/src/ocrrag_lib_llm/client.py:111`): ждёт
готовый ответ и возвращает `Reply`. Пока ответчик делает 3-6 шагов (`max_steps: 6`,
`turn_budget_s: 45`), экран показывает таймер. Стриминг начинается здесь, а не в UI.

## Границы

- Входит: `complete_stream()` для OpenAI-совместимого `/v1/chat/completions` с `stream=True`,
  склейка дельт, `[DONE]`, ошибки, таймауты, usage.
- Не входит: стриминг tool-calls (ответчик пока стримит только финальный текст), ретраи посреди
  потока, новые зависимости.

## Решения

- **Поток отдаёт дельты текста, а не «сырые» чанки.** `AsyncIterator[Delta]` с полем `text` и
  финальным `usage`; склейка в словарь сообщений - забота вызывающего.
- **Ошибка посреди потока - `LlmFailed`, а не тихий конец.** Клиент уже видел половину ответа;
  молчаливое «готово» превратило бы обрыв в неполный ответ без пометки.
- **Таймаут и backoff как в `_post`.** Повтор разрешён только до первого байта: повторять поток
  после дельт значит показать пользователю два начала.

## DoD

| DoD | Где |
|---|---|
| `stream-method` | `client.py`: `ChatClient.complete_stream(messages, *, tools=None, deadline=None) -> AsyncIterator[Delta]`; `Delta(text, finish_reason, usage)`; `stream_options.include_usage`; `deadline` - абсолютный `time.monotonic()` |
| `fake-sse-tests` | `tests/test_stream.py`: склейка дельт, role-only и пустая дельта пропускаются, `[DONE]`, usage отдельным чанком, `finish_reason` без `[DONE]` |
| `mid-stream-error` | `test_stream.py`: `httpx.ReadError` после первой дельты → `LlmFailed` без повтора; чистый обрыв без `[DONE]`/`finish_reason` → `LlmFailed` |
| `retry-before-first-byte` | `test_stream.py`: `ConnectError` и `503` до первой дельты повторяются; `429` после бюджета → `LlmFailed` |
| `no-new-dependency` | только `httpx` (`client.stream`/`aiter_lines`) и `anyio` из существующих зависимостей; `pyproject.toml`/`uv.lock` не менялись |
