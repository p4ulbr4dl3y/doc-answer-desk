---
id: s1-api-sse
owner: session-1
scope:
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - services/src/ocrrag_services/sessions.py
  - services/tests/
  - apps/web/src/api/schema.d.ts
  - docs/tasks/s1-api-sse.md
depends_on: [s1-session-log-v2, s1-web-transport-adr]
status: planned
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
  отдаёт `text/event-stream`; если `litestar>=2.25` не даёт `ServerSentEvent`, используется
  `StreamingResponse` с ручной сериализацией - решение фиксируется в тесте, а не в комментарии.
- **Отмена - часть контракта.** `request.is_disconnected` завершает `anyio` cancel scope вокруг хода
  агента: закрытая вкладка не должна дожигать 45-секундный бюджет LLM. Без этого теста таск не
  мержится.
- **Один sink на два потребителя.** Тот же `AnswerOptions.progress`, что собирает `steps` в
  `Pipeline.ask`, отдаёт события в поток; финальное событие - целый `AnswerResponse`, поэтому
  клиент, пропустивший дельты, всё равно получает ответ.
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
| `session-lifecycle` | `rename_session`/`delete_session` в `sessions.py`, `PATCH`/`DELETE /sessions/{id}`, 403 для чужой |
| `tests` | `apps/api/tests/`: порядок событий, отмена, права; `schema.d.ts` перегенерирован |
