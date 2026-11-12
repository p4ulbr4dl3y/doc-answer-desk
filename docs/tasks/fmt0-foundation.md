---
id: fmt0-foundation
owner: arena
scope:
  - docs/tasks/fmt0-foundation.md
  - docs/adr/0088-format-fidelity.md
  - docs/contracts/ports@2.md
  - packages/lib-office/**
  - packages/eval/**
  - services/src/ocrrag_services/policy.py
  - services/tests/**
  - apps/web/src/lib/wire.ts
  - data/golden/**
  - data/README.md
  - scripts/make_format_golden_docs.py
  - scripts/format_golden_manifest.py
  - docs/experiments/2026-11-11-format-fidelity.md
  - docs/EXPERIMENTS_INDEX.md
  - scripts/INVENTORY.md
depends_on: []
status: review
dod:
  - adr-0088-accepted
  - attrs-loss-protocol
  - golden-format-corpus
  - eval-formats-harness
  - make-check-green
---

# fmt0-foundation: fidelity-контракт форматов, протокол потерь и eval-харнесс

## Цель
Зафиксировать ADR-0088, ввести единый протокол учёта провенанса и потерь в `Document.attrs`
(`FidelityReport` + `PROVENANCE_ATTRS`), собрать детерминированный golden-корпус по всем
поддерживаемым форматам (`data/golden/formats/`) и реализовать подкоманду
`python -m ocrrag_eval formats` (CER/WER, F1 ячеек таблиц, точность типов блоков, IoU bbox,
проверка отсутствия тихих потерь).
