---
id: s1-core
owner: session-1
scope:
  - packages/core/**
  - docs/contracts/**
  - docs/adr/**
  - configs/pipeline/**
  - Makefile
depends_on: []
status: done
dod:
  - ports-and-typed-ir
  - conformance-self-test
  - walking-skeleton-e2e
  - make-check-green
---

# s1-core: ядро и контракты

## Цель
Ядро без единого реального движка: IR, порты, registry, pipeline, конformance-каркас,
зелёный `make check`. После мёржа контракты заморожены (`ports@1`), плагины можно писать параллельно.

## Сделано
- `types.py`: `Document/Page/Block/Chunk/ChunkVec/Hit/Answer/Citation`, options, `Capabilities`.
- `ports.py`: 8 портов + `SearchFn`; `PORTS`, `STAGE_ORDER`.
- `registry.py`: entry points, валидация версии/capabilities/settings, внятные ошибки.
- `spec.py` + `configs/pipeline/default.yaml`: пайплайн = данные.
- `pipeline.py`: `build/ingest/ask/aclose`, capability-валидация до `setup`, бюджет, citations.
- `fusion.py`, `packing.py`, `eval.py`: чистая арифметика (RRF, дедуп/порядок, метрики).
- `conformance/`: ocr, chunker, embedder, store, lexical + self-test на фейках.
- `testing/`: фейковые плагины для разработки без инфры (включая agentic-answerer).
- Тесты: 49, все зелёные. `ruff` + `pyright` strict на core.

## Не входит
Реальные OCR/эмбеддеры/БД, API/CLI, alembic, docker-compose, eval golden-set, baseline моделей.
