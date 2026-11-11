---
id: ocr-hybrid-page-safety
owner: arena
scope: [packages/plugin-ocr-hybrid/**]
depends_on: []
status: review
dod: [conformance-ocr, unit-negative-routing]
---

# Page-local hybrid OCR safety

Unify PDF routing per page, including raster-only PDFs and disabled native extraction.
Escalate empty, very short, garbled and low-confidence results independently of table routing.
Validate VLM candidates; retain the fast candidate with explicit `needs_review` metadata on
operational failure or invalid replacement. Never catch cancellation or programming errors.
Keep page decisions in flat document attrs (`hybrid.page.N.*`) without document text.

No port changes. Native completeness detection, region OCR, calibrated quality guarantees,
number reconciliation and production throughput measurement remain out of scope.
Thresholds are conservative configurable heuristics, not calibrated correctness probabilities.
`accepted` means basic checks passed, not verified transcription. Empty pages require review
until a visual blank-page classifier exists. Downstream rejection of `needs_review` is not
introduced here: callers must inspect the metadata.


## Configuration and diagnostics

- `min_ocr_chars: 5`: minimum stripped text length (empty text always requires review).
- `min_ocr_confidence: 0.5`: character-weighted block confidence threshold.
- `min_vlm_text_ratio: 0.5`: reject a replacement shorter than this fraction of the
  original non-whitespace text. This includes serialized table markup and is intentionally
  conservative; it can reject legitimate shorter transcriptions. Calibrate on real data.
- `vlm_for_tables: false` disables layout-driven escalation only. Quality-driven escalation
  remains active; the configured VLM is initialized for it. Set `vlm_engine_name: ""` and
  do not inject a VLM to run without one.

Image diagnostics: `hybrid.route`, `hybrid.status`, and, on escalation,
`hybrid.reasons` / `hybrid.validation`. PDF diagnostics: the same page-local keys under
`hybrid.page.<zero-based index>.*`, plus aggregate `hybrid.status`. A failed VLM
candidate retains the primary result as `needs_review`, not as verified output.
Operational VLM errors are recorded by class name only. Primary engine errors still
propagate; this slice does not implement primary-engine runtime recovery.

## Validation

- 42 targeted tests passed: hybrid unit/conformance and production sub-engine setup.
- Ruff check/format, architecture rules, size gate and diff whitespace checks passed.
- Full `make check`, live OCR accuracy and Firebat throughput were not measured.


## Follow-up

The index admission gate is implemented by `ocr-ingest-quality-gate` (ADR-0093):
`needs_review` now blocks new ingest/reindex and page OCR through Pipeline. The earlier
caller-only limitation above describes this first slice in isolation, not the combined tree.


Preprocessing follow-up: `ocr-scan-preprocessing` replaces the unconditional PDF transform
with an opt-in original-first contrast-only retry for both PDF page PNGs and images.
Native completeness and geometric transforms remain out of scope. Candidate replacement
now also checks preservation of existing numeric tokens, independently of preprocessing.


Completeness follow-up: `ocr-completeness` adds default-on PDF image/Form inspection and
raster foreground checks, frame-local TIFF routing and validated runtime VLM recovery
for typed primary failures. Earlier statements about unconditional primary error
propagation describe the initial slice, not the combined implementation.


## Pre-merge validation

Full `make check` and hermetic `make e2e` passed on 2026-11-11 after installing the
complete workspace. Earlier limited-environment test notes above are historical.
Live OCR accuracy and Firebat throughput remain unmeasured.
