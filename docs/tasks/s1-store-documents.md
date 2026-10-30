---
id: s1-store-documents
owner: session-1
scope:
  - packages/core/src/ocrrag_core/**
  - packages/core/tests/test_registry.py
  - packages/plugin-store-pgvector/**
  - docs/contracts/ports@2.md
  - docs/tasks/s1-store-documents.md
  - docs/adr/0024-store-document-stats.md
depends_on: [s1-api-hygiene]
status: done
dod:
  - document-stats-port
  - protocol-major
  - conformance
  - fake-store
  - pgvector-store
  - docs
  - make-check-green
---

# s1-store-documents: store@2 и перечисление документов

## Цель
Дать ядру и приложениям способ узнать, какие документы реально лежат в индексе, не
заводя второй источник правды. Это предусловие для `GET /documents` и осмысленного
фильтра `document_ids`. Решение - ADR-0024.

## Границы
- `packages/core/`: тип `DocumentStat`, метод `Store.document_stats`, карта
  `PROTOCOL_MAJOR`, проверка версии в registry и conformance, `FakeStore`.
- `packages/plugin-store-pgvector/`: `store@2` и групповой SQL-запрос.
- `docs/contracts/ports@2.md` описывает только изменившийся порт.
- HTTP-эндпоинт, `services` и `JobStatus` не входят: это T1b.

## Решения
- **Агрегаты, не только id.** `document_id`, `chunks`, `page_from`, `page_to` одним
  запросом; N+1 не нужен, страницы берутся из чанков.
- **Major bump.** Порт изменился, значит `store@2`; старые плагины отвергаются
  `ProtocolMismatch`, а не падают на первом вызове.
- **Одна карта версий.** `PROTOCOL_MAJOR` читают и registry, и conformance; третьей
  копии числа нет.
- **Состояние - источник истины.** Если документ удалён из стора, его нет и в
  `document_stats`; никакого кэша в приложении.

## DoD
| DoD | Где |
|---|---|
| `document-stats-port` | `types.DocumentStat`, `ports.Store.document_stats` |
| `protocol-major` | `ports.PROTOCOL_MAJOR`, `Registry.validate`, `test_the_store_major_is_two` |
| `conformance` | `check_store` в `packages/core/src/ocrrag_core/conformance/store.py` |
| `fake-store` | `FakeStore.document_stats`, `store@2` |
| `pgvector-store` | `PgVectorStore.document_stats`, `store@2`, `test_the_store_is_also_the_lexical_capability` |
| `docs` | `docs/contracts/ports@2.md`, ADR-0024 |
| `make-check-green` | `make check`, `make test-all` (integration требует Postgres) |
