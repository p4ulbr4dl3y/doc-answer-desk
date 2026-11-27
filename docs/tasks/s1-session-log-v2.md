---
id: s1-session-log-v2
owner: session-1
scope:
  - packages/session-jsonl/src/ocrrag_session_jsonl/log.py
  - packages/session-jsonl/src/ocrrag_session_jsonl/__init__.py
  - packages/session-jsonl/tests/
  - services/src/ocrrag_services/sessions.py
  - services/src/ocrrag_services/service.py
  - services/src/ocrrag_services/__init__.py
  - services/tests/
  - apps/web/src/api/schema.d.ts
  - docs/tasks/s1-session-log-v2.md
depends_on: [s1-answer-events-and-flags]
status: review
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
| `format-version` | `FORMAT_VERSION = 2`, `SUPPORTED_VERSIONS = {1, 2}`; `SessionStarted.version = 1` по умолчанию (старый файл), `start()` пишет 2; читатель отказывает неизвестной версии |
| `write-tool-events` | `ChatService.ask` передаёт `progress` коллектору `PipelineService.ask` и пишет `ToolCallEvent`/`ToolResultEvent` на каждый `HitsFound` (включая пустой поиск) |
| `read-v1` | `test_a_v1_journal_without_a_version_is_read_as_v1`: журнал без `version` читается, `steps` пустой |
| `steps-in-message` | `AgentStepView(step, kind, query, hits)`; `SessionMessage.steps`; `_steps_by_answer` привязывает tool-события к следующему ответу |
| `rename-event` | `SessionRenamed`; `effective_title` и `list_sessions` отдают последний заголовок, первая строка не переписывается |
| `unit-roundtrip` | `test_steps_survive_a_reload`, `test_the_last_rename_sets_the_title_and_keeps_the_header`; заголовок и шаги совпадают после записи и чтения |

## Последствия

- `SessionMessage` теперь публикует шаги, поэтому `schema.d.ts` перегенерирован; поле аддитивное, старые
  клиенты его просто не читают.
- `tool_call.arguments` - JSON `{"query": ..., "step": ...}`: `call_id` связывает пару, номер шага
  переживает чтение, а `HitRef` остаётся декларированным типом результата.
- `SessionLog.list_sessions` читает файл целиком, а не только первую строку: переименование - это
  событие, и его нельзя увидеть в заголовке.
- `PipelineService.ask` получил `progress`, чтобы сервис мог писать шаги; `s1-api-sse` передаст тот же
  sink в поток.
- Удаление и HTTP-переименование - в `s1-api-sse`; здесь только формат и чтение.

## Почему снова review
`86c1d31 fix(web): keep the recent dialogues to the window and group them by day` изменил
`packages/session-jsonl` уже после закрытия задачи: `log.py`, `__init__.py`, `tests/test_log.py`
получили 66 строк. Код в PR смотрит `make arch-scope`, поэтому задача открыта, пока эти строки
не прочитаны на ревью.
