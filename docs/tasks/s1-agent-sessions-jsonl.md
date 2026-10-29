---
id: s1-agent-sessions-jsonl
owner: session-1
scope:
  - packages/core/**
  - packages/session-jsonl/**
  - packages/plugin-answerer-agent/**
  - docs/contracts/ports@1.md
  - docs/tasks/s1-agent-sessions-jsonl.md
  - pyproject.toml
  - uv.lock
depends_on: [s1-agent-answerer, s1-answerer-conformance-tool-hits]
status: done
dod: [turn-history-in-core, jsonl-session-log, agent-uses-history, two-turn-replay-test, make-check-green]
---

# s1-agent-sessions-jsonl: журнал сессий и история хода

## Цель
Многоходовый диалог без хранения состояния в ядре. Сессия - это append-only JSONL-журнал
событий; приложение читает последние ходы и передаёт их в answerer. Ядро остаётся stateless.

## Решение
- `Turn` в core types; `AnswerOptions.history` - вход answerer, не настройка пайплайна.
- `Pipeline.ask(..., history=...)` копирует ходы в `AnswerOptions` перед вызовом answerer.
- Новый пакет `packages/session-jsonl` (`ocrrag-session-jsonl`, не порт и не плагин):
  - один файл на сессию `data/sessions/<id>.jsonl`, первая строка - `SessionStarted`;
  - события `user`, `tool_call`, `tool_result`, `assistant` с `v`, `seq`, `ts`;
  - append через `O_APPEND` + `flock` + `fsync`, один писатель на сессию;
  - reader терпит обрезанную последнюю строку, но падает на битой середине;
  - `history(limit)` отдаёт `Turn`-ы из `user`/`assistant`;
  - `list_sessions()` читает только первую строку каждого файла.
- Агентский плагин вставляет `opts.history` в `messages` перед текущим вопросом.

## Почему JSONL, а не Postgres
Пока нет `apps/api`, один процесс и один пользователь. JSONL даёт replay, отсутствие миграций
и удаление сессии файлом. При появлении API с конкурентными записями primary станет Postgres
`agent.*`, а JSONL останется форматом экспорта/replay; двойной записи не будет.

## Не входит
- экспорт tool-событий из агентского плагина: `answer()` возвращает только финальный
  `Answer`, цикла поиска наружу нет; формат журнала под них готов;
- схема Postgres и API-репозиторий;
- шифрование журнала и TTL-политика (каталог в `.gitignore`, права `0600`);
- хранение полных текстов чанков в журнале: только `chunk_id`, score и citation snippet.

## DoD
- `AnswerOptions.history` и `Pipeline.ask(..., history=...)` покрыты тестом.
- `SessionLog`: start/append/read/history/list, защита от path traversal, битый хвост.
- Агентский плагин отправляет историю перед текущим вопросом.
- Тест replay: два хода, цитата из первого хода восстанавливается из журнала.
- `make check` зелёный.
