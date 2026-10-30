---
id: s1-api-sessions
owner: session-1
scope:
  - apps/api/**
  - services/**
  - tests/e2e/**
  - docs/tasks/s1-api-sessions.md
  - docs/adr/0026-session-read.md
depends_on: [s1-api-surface]
status: done
dod:
  - session-detail
  - message-projection
  - session-pagination
  - message-pagination
  - scope-and-ownership
  - e2e-coverage
  - make-check-green
---

# s1-api-sessions: диалог на чтение и страницы списка

## Цель
Сделать сессии двусторонними: если `ask` записал разговор, клиент должен уметь
перечитать его по HTTP, не открывая файл на сервере. Список сессий получает
пагинацию, чтобы ответ не рос вместе с историей. Решение - ADR-0026.

## Границы
- `services/`: `SessionMessage`, `SessionPage`, `SessionDetail`, `read_session`,
  `list_session_page`, `check_session_owner`, `DEFAULT_PAGE_SIZE`/`MAX_PAGE_SIZE`;
  `list_sessions` остаётся для CLI.
- `apps/api/`: `GET /sessions/{session_id}`, `limit`/`before` на обоих роутах,
  `next_before` в ответе списка.
- Формат JSONL не меняется: `ToolCallEvent`/`ToolResultEvent` не публикуются.
- Запись в сессию, стриминг и паритет `k`/`candidates` у `/ask` - не входят.

## Решения
- **Диалог, не журнал.** Публикуются только `user`/`assistant` с `seq`, `ts` и
  `citations`; tool-события - внутренняя память answerer'а.
- **Чтение без namespace.** Журнал принадлежит индексу, а не ревизии пайплайна
  (ADR-0020), поэтому история читается после смены answerer'а или версии корпуса.
- **Один scope.** `sessions:read` на список и содержимое; чужой id - `404`
  (`SessionNotFound`), а не `403` (ADR-0021 §6).
- **Keyset-курсоры.** Список - `before=<session_id>`, сообщения - `before=<seq>`.
  Неизвестный курсор - `400 ConfigError`: молчаливый сброс дал бы дубликаты.
- **Страница диалога - с конца.** По умолчанию свежие сообщения, `next_before` ведёт к
  началу; внутри страницы порядок хронологический.
- **Границы в `services`.** `50` по умолчанию, `200` максимум, схема дублирует предел
  (ADR-0023).

## DoD
| DoD | Где |
|---|---|
| `session-detail` | `recorded_session` в `apps/api/src/ocrrag_api/app.py`, `read_session`, `test_session_detail_returns_the_dialogue` |
| `message-projection` | `SessionMessage`, `_to_message`, `test_read_session_returns_the_dialogue_in_order` |
| `session-pagination` | `list_session_page`, `test_session_list_paginates`, `test_list_session_page_walks_backwards_by_cursor` |
| `message-pagination` | `limit`/`before` в `read_session`, `test_session_messages_page_towards_the_start`, `test_read_session_pages_towards_the_start` |
| `scope-and-ownership` | `check_session_owner`, `test_a_foreign_session_cannot_be_read`, `test_reading_sessions_needs_the_scope`, `test_a_session_is_private_to_its_owner`, `test_missing_scope_is_403_not_401` |
| `e2e-coverage` | `tests/e2e/test_api_skeleton.py` (диалог читается обратно) |
| `make-check-green` | `make check`, `make e2e` |
