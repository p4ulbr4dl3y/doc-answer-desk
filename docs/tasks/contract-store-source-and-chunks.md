---
id: contract-store-source-and-chunks
owner: session-1
scope:
  - packages/core/**
  - docs/contracts/**
  - docs/adr/**
  - packages/plugin-store-pgvector/**
  - services/**
  - apps/api/**
  - docs/tasks/contract-store-source-and-chunks.md
depends_on: [s1-store-documents, s1-api-ui-surface]
status: proposed
dod:
  - adr-store-v3
  - ports-v3-doc
  - documentstat-source
  - store-chunk-read
  - conformance-store-v3
  - pgvector-implementation
  - wire-endpoints
  - ui-gap-closed
---

# contract-store-source-and-chunks: имя документа и чтение цитаты

## Зачем
UI-инспектору (ADR-0028) не хватает двух вещей, и обе упираются в контракт `Store`:

1. **Читаемое имя документа.** `DocumentStat` несёт только `document_id` (хеш),
   `chunks`, `page_from`, `page_to`. Список корпуса - это список хешей, а пользователь
   ищет по имени файла. `Document.source` в ядре есть, но стор его не возвращает, а
   `Hit.source` - это имя движка (`"pgvector"`), не документа.
2. **Чтение цитаты.** `Citation` несёт `snippet`, `/search` - полный текст чанка, но
   «клик по цитате → исходная страница» требует чтения по id: `Store` умеет только
   `query`/`document_stats`/`count`. Показать страницу вокруг цитаты сейчас нечем.

## Предлагаемая форма (store@3)
- `DocumentStat.source: str = ""` - uri, который коннектор дал документу. Пустая строка
  для записей, проиндексированных до v3, и для сторов, которые source не хранят.
- `Store.read(ns, refs: Sequence[ChunkRef]) -> tuple[Chunk, ...]` либо
  `Store.chunks(ns, document_id, *, page_from=None, page_to=None)`: выбрать одно, а не
  оба. Второй вариант ближе инспектору («страница вокруг цитаты»), первый - точечнее.
  Решение - в ADR, до правки `ports.py`.
- `services`: `document_page` получает `source` из статистики, появляется
  `read_chunk(principal, chunk_id)` под scope `search`.
- `apps/api`: `source` в `DocumentInfo`; `GET /chunks/{chunk_id}` с
  `{document_id, page_from, page_to, text, source}`.
- Изображения страниц не входят: IR хранится в OCR-кэше (ADR-0008), его чтение - третий
  контракт. Сначала текст.

## Почему версия, а не «поле с дефолтом»
Правило репозитория: контракт меняется только вместе с `port@N+1`, conformance и ADR.
Аддитивное поле без версии протащило бы «старый стор» в новый UI молча - ровно тот
класс дефектов, от которого защищают ARCH019/ARCH026 и фикстуры.

## Владельцы и порядок
- `packages/core/**`, `docs/contracts/**` - S1; `packages/plugin-store-pgvector/**` -
  автор плагина (сейчас `s2-store-pgvector` в работе: сначала согласовать окно).
- Порядок: ADR store@3 → `ports.py` + `docs/contracts/ports@3.md` → conformance-сьют →
  `FakeStore` → pgvector (миграция не нужна, `source` уже есть в таблице документов или
  добавляется колонкой) → `services` → `apps/api` → e2e.
- Оценка: ~350-400 строк без миграции, то есть на границе лимита PR; при чтении по id
  и по странице сразу - резать на два таска.

## DoD
| DoD | Что значит |
|---|---|
| `adr-store-v3` | ADR с выбором `read` vs `chunks` и обоснованием |
| `ports-v3-doc` | `docs/contracts/ports@3.md`, ARCH023 зелёный |
| `documentstat-source` | `source` в статистике и в `DocumentInfo` |
| `store-chunk-read` | метод чтения + `FakeStore` + conformance |
| `conformance-store-v3` | `check_store` покрывает новое чтение и пустой namespace |
| `pgvector-implementation` | реализация в `plugin-store-pgvector`, integration-тест |
| `wire-endpoints` | `GET /chunks/{chunk_id}`, `source` в `/documents` |
| `ui-gap-closed` | e2e: цитата → чанк по id |
