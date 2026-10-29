# ocrrag-session-jsonl

Append-only JSONL journal for agent sessions. Это не порт и не плагин: библиотека уровня
приложения. Ядро о ней не знает и остаётся stateless - история приходит в answerer
per-request через `AnswerOptions.history`.

```
data/sessions/<session_id>.jsonl
```

Один файл на сессию, первая строка - `SessionStarted` (`namespace`, `pipeline_hash`,
`model`, `title`), дальше события `user`, `tool_call`, `tool_result`, `assistant`.
Каждая строка несёт `v` (версия схемы), `seq` и `ts`.

## Использование

```python
from ocrrag_session_jsonl import AssistantMessage, SessionLog, UserMessage

log = SessionLog("data/sessions")
await log.start("s-1", namespace=pipeline.namespace, pipeline_hash=spec.hash())

history = await log.history("s-1", limit=10)  # -> tuple[Turn, ...]
await log.append("s-1", UserMessage(text="а штраф?"))
answer = await pipeline.ask("а штраф?", history=history)
await log.append(
    "s-1", AssistantMessage(text=answer.text, citations=answer.citations, attrs=answer.attrs)
)
```

`history()` читать до `append()` текущего вопроса, иначе текущий ход попадёт в историю.

## Гарантии

- `seq` присваивает журнал под `flock`; значение из события игнорируется. Replay не зависит
  от времени, дубликатов нет.
- Запись: `O_APPEND` + `flock` + `fsync`, один писатель на сессию.
- Обрезанная последняя строка (падение во время записи) отбрасывается читателем и
  отсекается следующим `append`; битая строка в середине - `SessionCorrupt`.
- `session_id` валидируется (`[A-Za-z0-9][A-Za-z0-9_-]{0,127}`), выход из каталога невозможен.
- Файл создаётся с правами `0600`. `data/sessions/` в `.gitignore`: там вопросы и сниппеты.

## Про tool-события

Схема знает `tool_call` и `tool_result` (в `tool_result` только `chunk_id` и score), но
текущий `AgentAnswerer` возвращает лишь финальный `Answer`: его цикл поиска наружу не
выставлен. Поэтому приложение пишет `user`/`assistant`, а tool-события появятся, когда у
answerer-а будет трейс-фасад. Формат журнала под них уже готов, менять `v` не придётся.

## Чего здесь нет

- списка сессий с фильтрами и поиском: `list_sessions()` читает только первую строку файлов.
- Конкурентных пользователей, транзакций и прав: при появлении `apps/api` primary станет
  Postgres, а JSONL останется форматом экспорта/replay.
- Полных текстов чанков: в `tool_result` только `chunk_id` и score, в цитатах - snippet.
