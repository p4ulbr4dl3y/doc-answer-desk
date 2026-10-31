---
id: s1-session-log-v2
owner: session-1
scope:
  - packages/session-jsonl/src/ocrrag_session_jsonl/log.py
  - packages/session-jsonl/tests/
  - services/src/ocrrag_services/sessions.py
  - services/tests/
  - docs/tasks/s1-session-log-v2.md
depends_on: [s1-answer-events-and-flags]
status: planned
dod:
  - format-version
  - write-tool-events
  - read-v1
  - steps-in-message
  - rename-event
  - unit-roundtrip
---

# s1-session-log-v2: шаги агента переживают перезагрузку

## Зачем

`ToolCallEvent` и `ToolResultEvent` объявлены в журнале (`packages/session-jsonl/src/ocrrag_session_jsonl/log.py:74`)
и не пишутся нигде, кроме тестов `packages/session-jsonl/tests/test_log.py`. `SessionMessage`
(`services/src/ocrrag_services/sessions.py:50`) отдаёт только текст ответа, поэтому после F5
пользователь видит результат поиска без того, как он был найден.

## Границы

- Входит: версия формата, запись tool-событий, `SessionMessage.steps`, переименование диалога как
  событие, чтение журналов v1.
- Не входит: форк сессии, экспорт в Markdown, удаление файла (это HTTP-таск), изменение пути и
  имени файла сессии.

## Решения

- **Версия формата в первой строке.** `SessionStarted` получает `version: int = 2`; читатель
  принимает 1 и 2, писатель пишет 2. Журнал append-only и лежит у пользователя, поэтому «мы
  обновились» не может означать «старые диалоги не открываются».
- **Шаги хранятся как события, а не полем ответа.** `ToolCallEvent`/`ToolResultEvent` уже описаны;
  `SessionMessage.steps` собирается при чтении, поэтому потоковый и не-потоковый ход пишутся
  одинаково.
- **Переименование - событие, а не правка строки.** Append-only: последнее `SessionRenamed` для
  `session_id` задаёт заголовок, история остаётся целой.

## DoD

| DoD | Где |
|---|---|
| `format-version` | `version` в `SessionStarted`, константа `FORMAT_VERSION = 2` |
| `write-tool-events` | `ChatService.ask` пишет `ToolCallEvent`/`ToolResultEvent` из шагов ответа |
| `read-v1` | тест: журнал без `version` читается, `steps` пустой |
| `steps-in-message` | `SessionMessage.steps: tuple[AgentStepView, ...]`, `read_session` их отдаёт |
| `rename-event` | `SessionRenamed`, последнее событие задаёт `SessionInfo.title` |
| `unit-roundtrip` | запись → чтение → те же шаги, тот же заголовок |
