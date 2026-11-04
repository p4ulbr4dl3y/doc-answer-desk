---
id: fix-h-layout-pdf
owner: session-h
scope:
  - packages/lib-pdf/**
  - packages/lib-layout/**
  - packages/core/src/ocrrag_core/pipeline_ingest.py
  - packages/core/tests/**
  - services/src/ocrrag_services/use_cases/pages.py
  - services/src/ocrrag_services/use_cases/documents.py
  - services/src/ocrrag_services/use_cases/retrieval.py
  - services/tests/**
  - docs/tasks/fix-h-layout-pdf.md
depends_on: [s1-lib-pdf, s1-layout-corrections]
status: doing
dod:
  - layout-store-calls-off-the-event-loop
  - one-page-render-is-o1
  - render-page-unit-test
  - layout-offload-test
  - make-check-green
---

# fix-h-layout-pdf: async-границы и рендер одной страницы

## Цель

Убрать два блокирующих дефекта в просмотре страниц:

1. Синхронный `LayoutStore` (чтение JSON, `json.dump`, `os.fsync`, `os.replace`)
   вызывался прямо из async use-case. Контракт порта не меняется: каждый вызов
   уходит в `anyio.to_thread.run_sync`.
2. `_render_png`/`_render_page` шли по `iter_pages` до запрошенного индекса и
   растеризовали все предыдущие страницы под `_PDFIUM_LOCK`. Новый
   `ocrrag_lib_pdf.render_page` открывает документ и рендерит только нужную
   страницу.

## DoD

- Вызовы `LayoutStore` в `pages.py`, `documents.py`, `retrieval.py` и
  `pipeline_ingest.py` выполняются в worker-потоке; тест сравнивает thread id.
- `render_page` не трогает страницы до запрошенной; тест считает вызовы
  `__getitem__`/`render` на фейковом документе.
- `make check` зелёный.
