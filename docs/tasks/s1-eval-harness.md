---
id: s1-eval-harness
owner: session-1
scope:
  - packages/eval/**
  - configs/experiments/**
  - docs/experiments/**
  - Makefile
depends_on: [s1-core]
status: planned
dod:
  - metrics-registry
  - golden-dataset-schema
  - snapshot-and-regression-gate
  - runs-on-fakes-in-ci
---

# s1-eval-harness: метрики, датасеты, гейт регрессии

## Цель
Любое изменение пайплайна (модель, чанкер, prompt, k) проверяется числом, а не мнением.
Отдельный пакет `packages/eval`, зависит только от core.

## Метрики
retrieval: `recall@k`, `mrr@k`, `ndcg@k`; ответ: `citation_precision`, `citation_recall`,
`exact_match`, `token_f1`, `refusal_correct`; операционные: `p50_ms`, `p95_ms`, `pages_per_s`.
Реестр метрик: имя -> функция(predictions, dataset) -> float, с версией.

## Датасет
JSONL, по строке на вопрос: `id, query, relevant_chunk_ids[], relevant_doc_ids[],
reference_answer?, must_refuse?`. Хранится вне репо (приватные документы), в репо — схема
и синтетический набор для CI.

## Гейт
Снапшот метрик в `docs/experiments/<date>-<slug>.json`; `make eval` падает, если
recall@10 или citation_precision упали больше чем на 2 п.п. против baseline.

## DoD
`make eval` на фейках зелёный в CI, снапшот пишется, регрессия ловится тестом.
