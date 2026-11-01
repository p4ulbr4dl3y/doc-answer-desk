---
id: s1-api-sse
owner: session-1
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/tests/
  - packages/lib-llm/src/ocrrag_lib_llm/client.py
  - packages/lib-llm/src/ocrrag_lib_llm/__init__.py
  - packages/lib-llm/tests/
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/answerer.py
  - packages/plugin-answerer-plain/tests/
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/answerer.py
  - packages/plugin-answerer-agent/tests/
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/auth.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - services/src/ocrrag_services/sessions.py
  - services/src/ocrrag_services/__init__.py
  - services/tests/
  - apps/web/src/api/schema.d.ts
  - docs/API.md
  - docs/adr/0021-auth-boundary.md
  - docs/tasks/s1-api-sse.md
depends_on: [s1-session-log-v2, s1-web-transport-adr]
status: done
dod:
  - sse-ask
  - sse-jobs
  - cancel-on-disconnect
  - session-lifecycle
  - tests
---

# s1-api-sse: поток ответа, поток очереди и жизнь диалога

## Зачем

`POST /ask` синхронный (`apps/api/src/ocrrag_api/app.py:412`), `/jobs` опрашивается вручную, а
диалог нельзя ни переименовать, ни удалить. Стриминг уже есть на транспорте и в ядре, но наружу не
выходит.

## Границы

- Входит: `POST /ask/stream`, `GET /jobs/stream`, `PATCH /sessions/{id}`, `DELETE /sessions/{id}`,
  отмена по разрыву соединения, сервисные функции переименования и удаления.
- Не входит: переподключение с `Last-Event-ID`, буферизация истории стрима на сервере, форк сессии,
  WebSocket.

## Решения

- **SSE поверх `fetch`-потока, без `EventSource`** (ADR-0034): иначе токен не передать. Сервер
  отдаёт `text/event-stream` через `litestar.response.ServerSentEvent`; `stream` проверяется
  тестом, а не комментарием.
- **Отмена - часть контракта.** `ASGIStreamingResponse.send_body` в Litestar следит за
  `http.disconnect` и закрывает генератор; `_stream_turn` ловит этот выход, отменяет свою task
  group, и ход агента отменяется вместе с ней. Закрытая вкладка не должна дожигать 45-секундный
  бюджет LLM: это проверяет отдельный тест, без него таск не мержится.
- **Один sink на два потребителя.** Тот же `AnswerOptions.progress`, что собирает `steps` в
  `Pipeline.ask`, отдаёт события в поток; `ChatService.ask` пишет журнал из тех же событий, а
  финальное событие - целый `AskResponse`, поэтому клиент, пропустивший дельты, всё равно
  получает ответ и одинаковый журнал.
- **Порядок событий фиксирован:** `step` → `hits` → `delta…` → `answer`; `GET /jobs/stream` шлёт
  снимок при подключении, затем изменения. Клиент не обязан додумывать состояние.
- **Переименование и удаление - сервисные операции с проверкой владельца**
  (`check_session_owner`, `sessions.py:298`), роуты только адаптеры.

## DoD

| DoD | Где |
|---|---|
| `sse-ask` | `POST /ask/stream`: `step`, `hits`, `delta`, `answer`; scope `ask` |
| `sse-jobs` | `GET /jobs/stream`: снимок при подключении, затем `stage`/`processed`/`state` |
| `cancel-on-disconnect` | тест: разрыв соединения отменяет ход, LLM-клиент не получает второй вызов |
| `session-lifecycle` | `rename_session`/`delete_session` в `sessions.py`, `PATCH`/`DELETE /sessions/{id}`, scope `sessions:write`, 404 для чужой |
| `tests` | `apps/api/tests/`: порядок событий, отмена, права; `schema.d.ts` перегенерирован |
