---
id: x2-one-answerer
owner: arena
scope:
  - packages/plugin-answerer-agent/**
  - packages/plugin-ocr-unlimited/**
  - packages/plugin-ocr-paddle/**
  - packages/lib-pdf/**
  - packages/plugin-rerank-colbert-http/**
  - packages/plugin-rerank-llamacpp/**
  - apps/api/src/ocrrag_api/__main__.py
  - configs/**
  - labs/**
depends_on: [x1-contextualizer-out]
status: review
dod: [unit, docs-check, adr]
---

# x2: в проде остаётся один ответчик, остальное — labs

Основание: ADR-0115.

## Что делается

- Класс «порт без потребителя» и «плагин без потребителя»: `plugin-rerank-colbert-http`
  удалён, `contextualizer` ушёл в x1.
- `plugin-ocr-hybrid`: ветка `preprocess_scans` и `lib-pdf/preprocess.py` удалены —
  препроцессинг сканов прод не вызывает.
- `plugin-ocr-unlimited`: кэш страниц (`cache.py`, `cache_dsn`, `cache_table`,
  `forget_document`) снят.
- `plugin-answerer-agent` не удалён, а вынесен в `labs/ocrrag_plugin_answerer_agent/` под
  прежним именем модуля: ~40 скриптов трека импортируют его, поэтому имя сохранено.
  Вместе с ним в `labs/` уехали его spec'и (`labs/specs/`) и `configs/pipeline/agent.yaml`.
- `configs/pipeline/*` и `configs/experiments/*` больше не упоминают снятых стадий и
  плагинов; `production.yaml.example` описывает прод-выбор.

## DoD

- `make check` зелёный, `labs/` не входит в workspace-пакеты.
- Каждый удалённый файл назван в ADR-0115.
