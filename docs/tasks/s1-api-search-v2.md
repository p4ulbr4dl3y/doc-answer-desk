---
id: s1-api-search-v2
owner: session-1
scope:
  - apps/api/**
  - apps/cli/**
  - services/**
  - tests/e2e/**
  - packages/core/src/ocrrag_core/__init__.py
  - docs/tasks/s1-api-search-v2.md
  - docs/adr/0022-read-only-retrieval.md
depends_on: [s1-api-search, s1-api-auth]
status: done
dod:
  - search-scope
  - shared-limits
  - k-and-candidates
  - flat-hit-dto
  - status-codes
  - parity-tests
  - make-check-green
---

# s1-api-search-v2: поиск как контракт, а не как отладочный роут

## Цель
Довести `POST /search` и `ocrrag search` до состояния, в котором они безопасны, не
расходятся с агентным retrieval и не публикуют внутренности индекса. Решения -
ADR-0022.

## Границы
- `services/` получает политику лимитов (`MIN/DEFAULT/MAX_SEARCH_K`,
  `MAX_SEARCH_CANDIDATES`, `MAX_QUERY_CHARS`), `k`/`candidates`/`max_per_document` и
  DTO `SearchHit`; scope `search`.
- `apps/api/` получает scope `search` в `DEFAULT_SCOPES`, плоский ответ, `200` на
  read-only POST, `503` на `DeadlineExceeded`.
- `apps/cli/` повторяет те же лимиты (`--limit`/`-k`, `--candidates`,
  `--max-per-document`), один хелпер пагинации, сниппет 280 символов как у цитат.
- `packages/core/` только экспортирует `dedupe_by_document` и `ScoreKind`; реализация
  и порты не меняются.
- Пагинация, GET, кэш, стриминг и rate limiting не входят.

## Решения
- **Лимиты в use case.** Адаптеры импортируют константы из `services`, проверка живёт
  рядом с `retrieve`, поэтому CLI, HTTP и внутренние вызовы получают один и тот же
  `ConfigError`.
- **`k` - длина, `candidates` - пул.** `pool=max(k, candidates)`, `retrieve(pool)`,
  дедупликация, `[:k]`: та же семантика, что в `run_search` агента.
- **`SearchHit` вместо `Hit`.** Плоская проекция без `order`/`block_ids`/`attrs`;
  `score_kind` едет вместе с оценкой, чтобы оценки не сравнивали вслепую.
- **`search` - отдельный scope.** Право получить чанки не равно праву получить ответ;
  дефолтный набор scope расширен, узкие токены остаются возможными.
- **`DeadlineExceeded` -> 503 в адаптере.** Ядро не ретраит дедлайн, но клиенту нужен
  сигнал «повтори позже», а не «баг».
- **Проверки вместо обещаний.** Parity-тест сверяет первый хит `search` с первой
  цитатой `ask`; e2e делает то же на walking skeleton.

## DoD
| DoD | Где |
|---|---|
| `search-scope` | `services/service.py`, `apps/api/auth.py`, `apps/api/tests/test_auth.py` |
| `shared-limits` | `services/service.py`, `apps/api/schemas.py`, `apps/cli/cli.py` |
| `k-and-candidates` | `PipelineService.search`, `test_candidates_widen_the_pool_the_reranker_sees` |
| `flat-hit-dto` | `services.SearchHit`, `apps/api/tests/test_api.py` (набор полей) |
| `status-codes` | `POST /ask` и `/search` -> 200, `DeadlineExceeded` -> 503 |
| `parity-tests` | `test_search_and_ask_see_the_same_first_hit`, `tests/e2e/test_api_skeleton.py` |
| `make-check-green` | `make check`, `make e2e` |
