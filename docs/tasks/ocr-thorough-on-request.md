---
id: ocr-thorough-on-request
owner: arena
scope: [packages/core/src/ocrrag_core/types.py, packages/core/src/ocrrag_core/__init__.py, packages/core/src/ocrrag_core/attrs.py, packages/core/src/ocrrag_core/pipeline.py, packages/core/src/ocrrag_core/pipeline_ingest.py, packages/core/tests/test_ocr_effort.py, packages/plugin-ocr-hybrid/src/ocrrag_plugin_ocr_hybrid/engine.py, packages/plugin-ocr-hybrid/tests/test_thorough_reading.py, services/src/ocrrag_services/**, services/tests/**, apps/api/src/ocrrag_api/**, apps/api/tests/test_reread_effort.py, apps/api/openapi.json, apps/web/**, scripts/size_baseline.json, scripts/web_size_baseline.json, docs/API.md, docs/design/journal.md, docs/adr/0094-thorough-reading-on-request.md, docs/ADR_INDEX.md, docs/tasks/ocr-thorough-on-request.md, docs/tasks/README.md, docs/OPEN_TASKS.md]
depends_on: [ocr-ingest-quality-gate]
status: review
dod: [unit, api, web-unit, docs-check]
---

# Read thoroughly on request, and show how each page was read

ADR-0094. A person can overrule the hybrid router, but only after a reading exists:

- `RawDoc.effort` (`auto` | `thorough`) and `Capabilities.thorough`; the pipeline refuses
  `thorough` for an engine that did not declare it. `OcrEngine.to_document` is unchanged.
- Hybrid OCR declares `thorough` when both a fast engine and a VLM are set up, sends a
  thorough page straight to the VLM, keeps its own validation, and never falls back to
  the fast reading under that name. A healthy text layer stays `digital`.
- `POST …/pages/{index}/reread?effort=` and `POST …/reread?effort=`; the job keeps
  `reread_thorough` in its journal and across a retry. `/v1/info` gets `ocr_thorough`.
- `GET …/pages` gets `readings[]` (`route`, `reasons`), and a page re-read rewrites that
  page's provenance. `hybrid.*` / `ocr.confidence.*` no longer leak as reader tags.
- Web: the reading stands beside the page number and under the document name; the page
  re-read becomes «Прочитать точно» where offered; the document re-read asks with a
  checkbox, off by default.

Not in this slice: an upload-time switch, a time estimate, a «fast only» choice.

## Validation

- `make check BASE=origin/main`, `make ui-check`, `make design`.
- No live VLM run: the thorough path is covered with fake engines only, so real timings
  and real model quality on forced pages are not claimed.
