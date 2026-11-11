---
id: ocr-completeness
owner: arena
scope: [packages/lib-pdf/**, packages/plugin-ocr-hybrid/**]
depends_on: [ocr-confidence-signals]
status: review
dod: [unit-mixed-pdf, unit-coverage, conformance-ocr, docs-check]
---

# Conservative completeness checks

Do not accept a healthy digital text layer as a complete page when a large image or
opaque Form XObject occupies it. Inspect root PDF image/form bounds under the library's
PDFium lock, clip and union areas; do not sum overlapping image rectangles. Forms are
conservatively suspicious because nested coordinate transforms are not reconstructed.

Check raster foreground coverage against candidate block boxes in its own page frame.
One bounded thumbnail, no learned detector or new dependencies. White/near-empty images
have no evidence of missing content. Unexplained dark pixels trigger escalation; the VLM
candidate is checked independently too. Figures with declared geometry count as covered.
Checks are heuristics: photos, stamps, borders and shadows can cause false positives;
full-page oversized boxes can hide missing text; faint content may not be detected.
This is not a detector of all missing text. `check_completeness` defaults true and can be
explicitly disabled by a trusted operator. No approval bypass or new port.

Geometry-changing nested-engine preprocessing cannot be mapped by this slice. Such
engines should disable their own rotation/cropping. Coverage without usable geometry
requires review when the raster has meaningful foreground.


## Additional safety fixes in the same page-local path

- Multi-frame images (including TIFF) use the same per-page path as PDFs; the single-page
  shape check is no longer incorrectly applied to the entire multi-frame document.
- A typed operational primary-engine failure can fall back to VLM. Its candidate must
  pass the same quality/coverage checks. If both fail, the result is explicitly
  `needs_review`; without an alternative engine the original error propagates.
  Cancellation/programming errors are not caught. No exception text is recorded.
- Deterministic generated block IDs now check collisions against existing engine IDs.
- A page-less input is refused instead of returned as an accepted empty document.

## Configuration

`check_completeness: true` is the default. `min_raster_area_fraction: 0.1` rejects the
native-only bypass when the clipped union of root image/form bounds occupies at least
10% of the PDF page. Root object inspection is capped at 4096 objects / 512 rectangles;
reaching a cap conservatively treats the page as fully opaque rather than running an
unbounded union calculation. `max_uncovered_ink_fraction: 0.35` is the permitted fraction
of sampled dark pixels outside OCR blocks. Thresholds are uncalibrated heuristics.

`hybrid.reasons` / `hybrid.validation` explain `uncovered_foreground` or
`coverage_unavailable`. PDF has page-local keys plus `native_bypass_rejected` for a
large raster/Form. A native-only page without large raster/forms is not rendered by
this slice: missing outlined/vector content on such pages remains a limitation.

## Validation and remaining limitations

- 173 library/Paddle/hybrid/production setup tests pass, 1 live-model test skipped.
- 326 core tests pass excluding configuration entry-point tests in this environment.
- Targeted Pyright, Ruff, architecture, size and whitespace checks pass.
- No full `make check`, live OCR calibration or Firebat throughput claim.
- Foreground heuristics do not detect all faint content and may flag photos, stamps and
  borders. A giant output box can falsely cover missing content. Geometry transforms in
  nested engines must remain off unless compatible with the source frame.
- Blank OCR still requires review; this does not introduce a blank-page approval classifier.
- A durable review queue/UI, semantic table/header checks, geometric normalization and
  migration away from legacy short document identifiers remain separate work.


## Pre-merge validation

Full `make check` and hermetic `make e2e` passed on 2026-11-11 after installing the
complete workspace. Earlier limited-environment test notes above are historical.
Live OCR accuracy and Firebat throughput remain unmeasured.
