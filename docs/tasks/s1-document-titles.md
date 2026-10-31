---
id: s1-document-titles
owner: session-1
scope:
  - packages/core/src/ocrrag_core/**
  - packages/core/tests/**
  - packages/plugin-store-pgvector/**
  - services/src/ocrrag_services/**
  - services/tests/**
  - apps/api/**
  - apps/web/**
  - docs/contracts/ports@5.md
  - docs/adr/0032-document-titles.md
  - docs/tasks/s1-document-titles.md
depends_on: [s1-canonical-document-store]
status: done
dod:
  - title-in-ir
  - deterministic-extraction
  - store-v5-port
  - conformance
  - pgvector-migration
  - services-api-fields
  - web-without-heuristics
  - docs
  - make-check-green
  - ui-check-green
---

# s1-document-titles: заголовок документа как данные

## Цель
Назвать документ его собственным заголовком, вычисленным один раз из OCR-блока
`type="title"`, и убрать все клиентские эвристики имени (slug, хеш, категория, первая
строка текста). Решение - ADR-0032, контракт - `store@5`.

## Границы
- `packages/core/`: `Document.title`, `DocumentStat.title`, `titles.py`
  (`normalize_title`, `document_title`), установка заголовка в `Pipeline.ingest_document`,
  `PROTOCOL_MAJOR["store"] = 5`, conformance и `FakeStore`.
- `packages/plugin-store-pgvector/`: `store@5`, колонка `title`, запись/чтение/stats,
  миграция с backfill из `_blocks`.
- `services`/`apps/api`: `title` в `DocumentInfo`, `DocumentPages`, `GET /documents` и
  `GET /documents/{id}/pages`.
- `apps/web`: имя из `title` → `source_name` → `source` → `Документ <id>`; удалены
  `sourceInfo`, `humanize`, `decodeSlug`, `headingFromText`, `TITLE_START`,
  `firstHeading`, `parseDocument`, `trimOverlap`, `isHeaderRow`; читатель и диалог цитаты
  работают на канонических страницах.
- OCR-движки, чанкер и retrieval не меняются.

## Решения
- **Заголовок - первое, что сказал OCR, а не то, что мы угадали.** Берётся первый блок
  `type="title"` в порядке чтения; `header` не участвует.
- **Нормализация детерминирована.** NFC, удаление control-символов, схлопывание
  пробелов, регистр сохраняется. Пустое значение, отсутствие букв, `<`/`>` или длина
  больше 300 символов - отказ, пробуется следующий блок.
- **Пустой заголовок допустим.** Клиент показывает `source_name`, затем имя файла из
  `source`, затем `Документ <id>`; ничего не выводится из slug, хеша или текста.
- **Миграция без пере-OCR.** SQL заполняет `title` из уже сохранённых `_blocks`.
- **`/chunks` остаётся в API, но веб его больше не использует.** Канонические страницы -
  единственный источник текста для читателя и цитаты; чанки - поисковый индекс.

## DoD
- `Document.title` и `DocumentStat.title` в IR; `store@5` и conformance проверяют
  round-trip.
- pgvector хранит и отдаёт `title`, миграция заполняет существующие документы.
- `/documents` и `/documents/{id}/pages` отдают `title`; сервисные и API-тесты это
  проверяют.
- `make check` и `make ui-check` зелёные; живой стек показывает заголовки и читает
  страницы без клиентского парсинга.
- ADR-0032 и `ports@5.md` приняты; предыдущая волна (`store@4`) не переписана.
