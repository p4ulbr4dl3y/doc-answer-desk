---
id: s1-api-search
owner: session-1
scope:
  - apps/api/**
  - apps/cli/**
  - services/**
  - docs/tasks/s1-api-search.md
depends_on: [s1-apps-api, s1-cli-sessions]
status: done
dod:
  - search-use-case
  - search-endpoint
  - search-cli
  - search-tests
  - make-check-green
---

# s1-api-search: выдача хитов без answerer

## Цель
Дать сети и CLI доступ к тому же retrieval, что использует `ask`, но без синтеза ответа:
вопрос -> ранжированные чанки с источником и оценкой. Нужно для отладки индекса, выдачи
в UI и сравнения retrieval-стадий без оплаты LLM.

## Границы
- `services/` получает `PipelineService.search(principal, query, *, k, flt)`: тонкая
  обёртка над `Pipeline.retrieve`, scope `ask` (чтение корпуса тем же правом, что и
  вопрос), пустой запрос -> `ConfigError`.
- `apps/api/` получает `POST /search`: `{query, document_ids, k}` -> `{namespace, hits}`.
  `k` ограничен 1..50 на границе, `Hit` отдаётся как есть (`chunk`, `score`,
  `score_kind`, `source`) - оценки несравнимы между стадиями, и клиент должен это видеть.
- `apps/cli/` получает `ocrrag search`: человекочитаемый список и `--json`.
- `apps/api` по-прежнему не видит `Pipeline` и плагины (ARCH030); второго composition
  root нет.
- Стриминг, пагинация за пределами `k`, кэш запросов и отдельный scope `search` не
  входят.

## Решения
- **Один retrieval на оба адаптера.** Логика живёт в `PipelineService`, поэтому CLI и
  HTTP не могут разойтись в фильтрах, размере выдачи и обработке пустого запроса.
- **`Hit` на проводе.** Схема ответа повторяет ядровой тип, как `AskResponse` уже
  повторяет `Answer`: маппинг в DTO добавил бы дрейф без пользы.
- **Новый scope не вводим.** Поиск не расширяет доступ к корпусу относительно `ask`;
  новый scope сломал бы существующие токены и потребовал бы правки ADR-0021.
- **`k` - окно retrieval, а не только длина выдачи.** С реранкером `k` задаёт и пул
  кандидатов, поэтому чанк ниже top-k до реранкера не доходит. Агентный answerer
  запрашивает широкий пул (`search_candidates`) и обрезает до `search_k`; у эндпоинта
  такой развилки нет - для отладочной выдачи предсказуемее один честный `k`.
- **ADR не нужен.** ADR-0018 уже фиксирует «HTTP-адаптер поверх services», порты и
  контракты ядра не меняются - это новый use case, а не новое решение.

## DoD
| DoD | Где |
|---|---|
| `search-use-case` | `services/src/ocrrag_services/service.py`: `PipelineService.search` |
| `search-endpoint` | `apps/api/src/ocrrag_api/app.py`: `POST /search`; `schemas.py`: `SearchRequest`/`SearchResponse` |
| `search-cli` | `apps/cli/src/ocrrag_cli/cli.py`: команда `search`, рендер хитов |
| `search-tests` | `apps/api/tests/test_api.py`, `apps/cli/tests/test_cli.py` |
| `make-check-green` | `make check`, `make e2e` |
