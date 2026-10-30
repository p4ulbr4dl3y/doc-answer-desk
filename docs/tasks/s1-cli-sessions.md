---
id: s1-cli-sessions
owner: session-1
scope:
  - services/**
  - apps/cli/**
  - tests/e2e/**
  - docs/tasks/s1-cli-sessions.md
  - docs/ARCHITECTURE.md
  - pyproject.toml
  - uv.lock
depends_on: [s1-cli-services-e2e, s1-agent-sessions-jsonl]
status: doing
dod:
  - chat-use-case
  - cli-session-flag
  - sessions-list
  - session-identity-guard
  - make-check-green
---

# s1-cli-sessions: история диалога в CLI

## Цель
Дать готовой `session-jsonl` первого потребителя и закрыть вопрос, кто владеет журналом:
use case в `services`, а не адаптер в `apps`. CLI остаётся тонким, API переиспользует тот же
`ChatService` без копирования логики.

## Границы
- `services/` получает `ChatService` и `list_sessions()`; `ocrrag_session_jsonl` - прямая
  зависимость сервисов, но не ядра и не приложений.
- `apps/cli/` получает `ask --session` и команду `sessions`; своих знаний о формате журнала
  у CLI нет.
- ADR-0009 не меняется: история остаётся данными запроса, ядро остаётся stateless.

## Решения
- **Журнал принадлежит use case.** Чтение истории до вопроса и запись `user`/`assistant`
  после ответа - оркестрация, а не рендеринг. `apps/cli` не импортирует
  `ocrrag_session_jsonl`; ARCH018 это проверяет.
- **Идентичность сессии проверяется до записи.** `namespace` и `pipeline_hash` из
  `SessionStarted` сверяются с собранным пайплайном; чужая сессия - `ConfigError`, а не
  тихая запись в другой индекс.
- **Один писатель.** `SessionLog` сериализует `seq` через `flock`; конкурентные писатели
  остаются ограничением формата (ADR-0009), API перейдёт на Postgres отдельным таском.
- **Заголовок из первого вопроса.** `title` по умолчанию - первые 80 символов вопроса,
  чтобы `ocrrag sessions` был полезен без отдельного `rename`.
- **Лимит истории - константа use case** (`history_limit=10` ходов), а не флаг CLI:
  параметр окна принадлежит политике диалога, не рендерингу.
- **Список сессий - DTO сервисов.** CLI не видит `SessionStarted`; `SessionInfo` фиксирует
  только безопасные поля (id, title, namespace, hash, model, ts).

## DoD
| DoD | Где |
|---|---|
| `chat-use-case` | `services/src/ocrrag_services/sessions.py`: `ChatService.open/ask/aclose`, `list_sessions` |
| `cli-session-flag` | `apps/cli/src/ocrrag_cli/cli.py`: `ask --session ID --sessions ROOT` |
| `sessions-list` | `ocrrag sessions --sessions ROOT [--json]` |
| `session-identity-guard` | тест: сессия другого namespace даёт `ConfigError` до записи |
| `make-check-green` | `make check`, `make e2e`, `make docs-check` |
