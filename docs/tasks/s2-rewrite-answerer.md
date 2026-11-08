---
id: s2-rewrite-answerer
owner: session-2
scope:
  - packages/plugin-answerer-rewrite/**
  - configs/pipeline/**
  - docs/tasks/s2-rewrite-answerer.md
  - pyproject.toml
  - uv.lock
status: doing
dod: [rewrite-answerer-plugin, answerer-conformance, make-check-green]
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
