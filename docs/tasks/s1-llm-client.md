---
id: s1-llm-client
owner: session-1
scope:
  - packages/lib-llm/**
  - packages/plugin-answerer-agent/**
  - packages/core/src/ocrrag_core/errors.py
  - packages/core/tests/test_foundation.py
  - docs/adr/0013-llm-transport-lib.md
  - docs/tasks/s1-llm-client.md
depends_on: [s1-agent-answerer]
status: doing
dod: [lib-without-entry-point, one-status-to-error-table, answerer-on-lib, embed-failed-is-permanent, tests-green]
---

# s1-llm-client: один чат-клиент на все LLM-плагины

## Почему
Агентный answerer и будущая контекстуализация говорят с одним и тем же
`/v1/chat/completions`. Сейчас транспорт скопирован в три плагина, и копии уже разошлись:
4xx в embedder'е ретраился, потому что `EmbedFailed` был наследником `TransientError`.
Наследование плагинов запрещено, поэтому общий слой - библиотека.

## Что сделано
- `packages/lib-llm` (`ocrrag-lib-llm`, `ocrrag_lib_llm`): `ChatClient`, `Reply`, `ToolCall`,
  `chat_path_for`. Ретраи и маппинг статусов - внутри; промпты и циклы - снаружи.
- `plugin-answerer-agent` строит `ChatClient` в `setup()`; `_chat` стал адаптером на один
  вызов, `_parse`/`_backoff`/`_tool_calls`/`_snippet`/`_where` удалены.
- `errors.EmbedFailed` наследуется от `PermanentError`; ядро больше не ретраит 4xx эмбеддера.
- `docs/adr/0013-llm-transport-lib.md`: почему библиотека, а не порт и не базовый класс.

## Проверки
- lib: пути `/v1` не дублируются, заголовки и `api_key` доходят, `tools` не отправляется
  пустым, tool calls парсятся, 4xx -> `PermanentError` без ретрая, 5xx/429 -> `LlmFailed`
  после исчерпания `retry_attempts`, битое тело -> `PermanentError`.
- answerer: прежний набор тестов зелёный, `llm_calls` считает раунды.
- `make check` зелёный.

## Не входит
- перевод embedder и reranker на общий транспорт: другие эндпоинты и `ubatch`;
- порт `llm` и смена бэкенда из yaml: второго бэкенда нет;
- стриминг и prompt caching: появится вместе с контекстуализацией, если понадобится.
