---
id: ocr-ingest-quality-gate
owner: arena
scope: [packages/core/src/ocrrag_core/ocr_quality.py, packages/core/src/ocrrag_core/pipeline_ingest.py, packages/core/src/ocrrag_core/pipeline_catalog.py, packages/core/src/ocrrag_core/attrs.py, packages/core/tests/test_ocr_quality_gate.py, docs/SECURITY.md, docs/adr/0093-ocr-quality-gate.md, docs/ADR_INDEX.md]
depends_on: [ocr-hybrid-page-safety]
status: review
dod: [unit-negative-ingest, unit-reindex, docs-check]
---

# Fail closed on explicit OCR quality failures

Reject documents marked `hybrid.status` or `hybrid.page.N.status` other than `accepted`
before chunking/embedding/store replacement. Unmarked legacy engines remain supported.
Protect page/region OCR before its Document metadata is discarded. Fresh engine quality
metadata must not be overwritten by previous user attrs. Metadata editing cannot clear,
forge or approve a hybrid status. No OCR/store port methods or DTO fields change.

This slice is an index admission gate, not a durable quarantine queue or review UI.
Reject the whole mixed document instead of indexing an apparently complete subset.
A failed reread preserves the prior index atomically. Existing indexed failures are not
retroactively purged, and existing upload dedupe still returns the old indexed version.
Original staged upload bytes retain existing blob lifecycle; rejected OCR candidates are
not persisted separately. Manual corrections are not an approval bypass; a fresh passing
OCR result is required. Visual diagnostics and retry calibration remain separate work.


## Validation

- 18 admission-policy tests pass (negative ingest, reindex, reread, metadata protection).
- 325 core tests pass excluding `test_configs.py`, which requires installed workspace
  plugin entry points not present in the minimal sandbox environment.
- 42 hybrid OCR / production setup tests pass.
- Architecture and size checks pass. Full `make check` and live OCR/Firebat measurements
  are not claimed. Review queue/UI and visual completeness checks remain unimplemented.


## Pre-merge validation

Full `make check` and hermetic `make e2e` passed on 2026-11-11 after installing the
complete workspace. Earlier limited-environment test notes above are historical.
Live OCR accuracy and Firebat throughput remain unmeasured.
