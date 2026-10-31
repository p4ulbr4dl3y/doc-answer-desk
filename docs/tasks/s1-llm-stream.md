---
id: s1-llm-stream
owner: session-1
scope:
  - packages/lib-llm/src/ocrrag_lib_llm/client.py
  - packages/lib-llm/tests/
  - docs/tasks/s1-llm-stream.md
depends_on: [s1-web-transport-adr]
status: planned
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
| `stream-method` | `complete_stream(messages, *, tools=None, deadline=None) -> AsyncIterator[Delta]` |
| `fake-sse-tests` | unit на записанном SSE: дельты, пустая дельта, `[DONE]` |
| `mid-stream-error` | unit: разрыв после первой дельты поднимает `LlmFailed` |
| `no-new-dependency` | те же `httpx`/`anyio`, `uv.lock` не меняется ради потока |
