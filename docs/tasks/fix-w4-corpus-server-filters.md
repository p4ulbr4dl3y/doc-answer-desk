---
id: fix-w4-corpus-server-filters
owner: session-w4
scope:
  - services/src/ocrrag_services/use_cases/documents.py
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/policy.py
  - services/src/ocrrag_services/__init__.py
  - services/tests/
  - apps/api/src/ocrrag_api/routes/documents.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/lib/corpus.ts
  - apps/web/src/lib/corpus.test.ts
  - apps/web/src/routes/CorpusScreen.tsx
  - apps/web/e2e/corpus-facets.spec.ts
  - docs/adr/0065-corpus-filters-on-server.md
  - docs/tasks/fix-w4-corpus-server-filters.md
depends_on: [s1-web-facets, s1-api-document-meta]
status: planned
dod:
  - server-origin-filter
  - server-attr-filter
  - server-facets
  - hide-provenance
  - web-url-state
  - service-tests
  - e2e-tag-filter
---

# fix-w4-corpus-server-filters: корпус фильтруется до курсора

## Зачем

Экран корпуса сужает загруженную страницу локально: документ с нужным тегом на второй
странице не находится, `total` считает нефильтрованный корпус, а фасеты описывают окно,
а не коллекцию. ADR-0065 переносит `origin`/`attrs` на сервер и отдаёт фасеты по всему
корпусу.

## Границы

- Входит: параметры `origin` и `attrs` у `GET /documents`, фильтрация до курсора и
  `total`, `facets` в ответе, серверный список provenance-ключей, переход веба на
  серверное состояние и удаление локального сужения.
- Не входит: миллионы документов и агрегаты в сторе, новый метод порта, сохранённые
  фильтры, `table_count`/`low_confidence`, изменение семантики `q`.

## Решения

- **Порт не меняется.** `document_stats()` уже отдаёт `origin` и `attrs`, поэтому
  фильтр и фасеты - политика сервиса. Новый метод порта появится только вместе с
  агрегатами в сторе.
- **Одно множество на запрос.** `q` → `origin`/`attrs` → `sort` → `total` → `after`.
  Курсор не может перескочить документ, который не прошёл фильтр.
- **Фасеты после `q`, до чипов.** Выбранный тег не стирает альтернативы; текстовый
  поиск сужает и список, и фасеты.
- **Provenance - на сервере.** Один список ключей на оба клиента; запрос с таким
  ключом отвергается, чип не появляется.
- **Веб хранит только состояние.** URL, подписи, debounce и отрисовка остаются;
  `filterDocuments`, `originFacets`, `tagFacets` и `matchesFilters` удаляются.

## DoD

| DoD | Где |
|---|---|
| `server-origin-filter` | `document_page` и route принимают повторяющийся `origin`, включая `unknown` |
| `server-attr-filter` | повторяющийся `attrs=key=value`, «и» между парами, `400` на пустой ключ и provenance |
| `server-facets` | `DocumentsResponse.facets` по всему корпусу после `q` |
| `hide-provenance` | один список ключей в `services`, фасеты и запрос его соблюдают |
| `web-url-state` | `CorpusScreen` читает/пишет `origin` и `attrs` в URL, локального сужения нет |
| `service-tests` | `services/tests/` на фильтр до курсора, `total`, фасеты и provenance |
| `e2e-tag-filter` | Playwright: тег на второй странице находится, счётчик и чипы совпадают |
