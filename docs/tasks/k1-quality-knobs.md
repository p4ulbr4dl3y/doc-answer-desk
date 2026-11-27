---
id: k1-quality-knobs
owner: arena
scope:
  - packages/core/src/ocrrag_core/fusion.py
  - packages/core/src/ocrrag_core/spec.py
  - packages/core/tests/**
  - packages/plugin-store-pgvector/**
  - packages/plugin-chunker-layout/**
  - packages/eval/tests/**
depends_on: [x1-contextualizer-out]
status: review
dod: [unit, greenfield-migration]
---

# k1: качественные ручки задаёт spec, а не плагин

Основание: ADR-0123.

## Что делается

- `fusion.reciprocal_rank_fusion` больше не имеет `k=60` по умолчанию: демпфирование —
  качественная ручка, её называет вызывающий (`retrieve.rrf_k` в spec).
- `spec.py`: `QUALITY_KNOBS = {("retrieve", "rrf_k"), ("rerank", "top_n")}` и подсказка
  `ConfigError` вместо голого pydantic «Field required» — забытую ручку видно по имени.
- `plugin-store-pgvector`: `hnsw_ef_search`, `bm25_k1`, `bm25_b` обязательны; ширина
  вектора читается из типа колонки (`format_type`) в одной проверке, `column_dim` слит с
  `install_schema`.
- `plugin-chunker-layout`: `chars_per_token = None` по умолчанию — либо токенизатор, либо
  явное число. Догадка (4 символа/токен) молча ломала бюджет эмбеддера на кириллице.

## DoD

- `make check` зелёный; `tests/test_configs.py` проверяет, что каждый spec называет ручки.
