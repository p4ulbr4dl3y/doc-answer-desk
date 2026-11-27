---
id: s1-ask-window
owner: session-1
scope:
  - apps/api/**
  - apps/cli/**
  - services/**
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/tests/test_pipeline.py
  - docs/tasks/s1-ask-window.md
  - docs/adr/0027-ask-retrieval-window.md
depends_on: [s1-api-search-v2, s1-api-sessions]
status: done
dod:
  - core-window
  - service-policy
  - session-policy
  - api-parity
  - cli-parity
  - tests
  - make-check-green
---

# s1-ask-window: окно поиска у `ask`

## Цель
Довести паритет `ask` и `search`: клиент, который задаёт вопрос, должен уметь выбрать
окно retrieval (`k`) и ширину пула для reranker'а (`candidates`), не редактируя yaml.
`k=None` сохраняет прежнее поведение. Решение - ADR-0027.

## Границы
- `packages/core/`: `Pipeline.ask` принимает `k`/`candidates`, считает `wanted`/`pool` и
  обрезает выдачу до `wanted`; `hits` отменяет окно.
- `services/`: `check_window`, `PipelineService.ask`, `ChatService.ask` (проверка до
  журнала).
- `apps/api/`: `AskRequest.k`/`candidates` с теми же `ge`/`le`, что у `SearchRequest`.
- `apps/cli/`: `ask --limit/-k`, `ask --candidates`, проброс в use case.
- `max_per_document` у `ask` и стриминг - не входят.

## Решения
- **Окно в ядре.** `Pipeline.ask` - единственное место, где `retrieve.k` из
  спецификации встречается с запросом; адаптер не трогает `Pipeline` (ARCH030).
- **`k=None` - конфигурация.** Явный `--limit` фиксирует число, отсутствие - читает
  yaml. Это разные вещи, и CLI не подставляет `DEFAULT_SEARCH_K`.
- **`candidates` расширяет пул.** `pool = max(k, candidates)`, ответ видит первые `k`
  после rerank - та же формула, что в `PipelineService.search`.
- **`hits` сильнее окна.** Готовый retrieval не повторяется: harness уже заплатил за
  поиск, а `k`/`candidates` к нему не относятся.
- **Границы в `services`.** `1..50` для `k`, `1..200` для `candidates`; схема дублирует,
  CLI - `_int_between`, внутренний вызов - `ConfigError` (ADR-0023).
- **Сессия не создаётся на плохом окне.** `check_window` идёт до `_ensure_session`,
  поэтому отклонённый запрос не оставляет вопрос без ответа.

## DoD
| DoD | Где |
|---|---|
| `core-window` | `Pipeline.ask`, `test_ask_retrieves_the_requested_window` |
| `service-policy` | `check_window`, `PipelineService.ask`, `test_ask_forwards_the_retrieval_window`, `test_ask_window_is_bounded` |
| `session-policy` | `ChatService.ask`, `test_ask_window_is_forwarded_within_a_session`, `test_a_bad_window_does_not_create_a_session` |
| `api-parity` | `AskRequest.k`/`candidates`, `test_ask_accepts_the_search_window`, `test_ask_window_is_bounded` |
| `cli-parity` | `ask --limit/-k`/`--candidates`, `test_ask_limit_narrows_the_window`, `test_ask_accepts_the_short_k_alias`, `test_ask_limit_is_bounded` |
| `tests` | unit-тесты ядра, сервисов, HTTP и CLI; e2e не меняется |
| `make-check-green` | `make check`, `make e2e` |
