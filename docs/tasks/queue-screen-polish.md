---
id: queue-screen-polish
owner: arena
scope: [services/src/ocrrag_services/**, services/tests/**, apps/api/src/ocrrag_api/**, apps/api/tests/test_reread_effort.py, apps/api/openapi.json, apps/web/**, scripts/size_baseline.json, scripts/web_size_baseline.json, docs/API.md, docs/design/journal.md, docs/tasks/queue-screen-polish.md, docs/tasks/README.md, docs/OPEN_TASKS.md]
depends_on: [ocr-thorough-on-request]
status: review
dod: [unit, api, web-unit, docs-check]
---

# The upload screen says what is true and remembers what it was told

Four defects of «Загрузка», none of them a new decision (ADR-0094 stands):

- The formats sentence named «PDF, PNG и JPEG» in three places while the server takes
  fourteen types. One table in `lib/upload.ts`, keyed by the generated list, now feeds the
  picker's `accept`, the client check and every sentence. A file the browser mislabels
  passes on its suffix; a refusal says whether it was the format or the size.
- A thorough re-read looked like an ordinary one that had hung. Job status carries
  `reread_thorough`; the row says «перечитывание» / «точное перечитывание» / «из папки».
- «Очистить завершённые» did not survive a reload. The hidden ids live in `localStorage`
  (`ocrrag.queue.hidden`), pruned to what the server still holds.
- The queue did not say how a file was read. Each report in `documents[]` carries
  `read {digital, fast, vlm}` page counts, printed after the page count; all zero (and
  nothing printed) on a pipeline that reads one way only.

## Validation

- `make check BASE=origin/main`, `make ui-check`, `make design`, `make web-boundary`.
- Not seen in a browser (no Playwright here) and no live OCR run: wording and layout are
  covered by component tests only.
