---
id: s2-rewrite-answerer
owner: session-2
scope:
  - packages/plugin-answerer-rewrite/**
  - packages/plugin-answerer-plain/**
  - packages/lib-answer/**
  - packages/core/**
  - configs/pipeline/**
  - docs/tasks/s2-rewrite-answerer.md
  - docs/experiments/2026-11-10-rewrite-answerer.md
  - labs/rewrite_rollout_eval.py
  - pyproject.toml
  - uv.lock
status: done
dod: [rewrite-answerer-plugin, answerer-conformance, stand-eval-100-coverage, make-check-green]
---

# s2-rewrite-answerer: fallback rewriter answerer

## Цель
Альтернатива ReAct agent loop для глубокого поиска:
вместо многошагового цикла с tool-calling (который подвержен преждевременному stop,
схлопыванию лосса на boilerplate и зацикливанию) — детерминированный пайплайн из 2 шагов:
1. Вызов rewriter LLM: генерация N альтернативных запросов.
2. `search_many` через core `MultiSearchFn` (RRF fusion + rerank by anchor).
3. Plain ответ со строгим цитированием.

## Архитектура
- Плагин `packages/plugin-answerer-rewrite`, реализующий порт `answerer@2`.
- Инжектирует `deps.search_many` (`MultiSearchFn`).
- Поддерживает escalation (`ask(..., escalate=True)`), читает `opts.prior`.

## Результаты
- Conformance `check_answerer`: 7/7 тестов зеленые.
- Стенд на 41 строке мира v2 (`ba85939c`):
  - Coverage на `fact_elsewhere`: **19 / 19 (100.0%)** (против 36.8% у `search-v9`).
  - Tool calls: строго **1.0** (0 циклов, 0 premature stop).
  - Отчет: `docs/experiments/2026-11-10-rewrite-answerer.md`.
