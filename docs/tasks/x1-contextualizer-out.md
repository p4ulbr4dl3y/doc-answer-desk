---
id: x1-contextualizer-out
owner: arena
scope:
  - packages/core/**
  - packages/plugin-contextualizer-llm/**
depends_on: []
status: review
dod: [unit, conformance, docs-check, adr]
---

# x1: порт `contextualizer` удалён

Основание: ADR-0114, контракт `docs/contracts/ports@11.md`.

## Что делается

- `core`: из `ports.py`, `pipeline*.py`, `registry`, `errors` (`ContextFailed`),
  `conformance/`, `testing` убран порт `contextualizer`; `stage_kinds` больше его не знает.
- Плагин `packages/plugin-contextualizer-llm` удалён целиком вместе с тестами и
  `pyproject.toml`.
- Путь ингеста фиксирован в контракте: `connector -> ocr -> chunker -> embedder -> store`;
  `embedder` теперь требует `chunker`.
- `scripts/docs_check.py`: страница контракта со `status: frozen` не сверяется с живым
  набором портов — она описывает свою версию (иначе `ports@10` навсегда красен).

## DoD

- `make check`, conformance и `docs-check` зелёные; `ARCH0xx` не знает имени порта.
