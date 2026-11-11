---
id: ocr-confidence-signals
owner: arena
scope: [packages/plugin-ocr-paddle/**, packages/plugin-ocr-hybrid/**, packages/core/src/ocrrag_core/attrs.py, packages/core/src/ocrrag_core/pipeline_catalog.py, packages/core/tests/test_ocr_quality_gate.py]
depends_on: [ocr-scan-preprocessing]
status: review
dod: [unit-confidence, conformance-ocr, docs-check]
---

# Preserve recognizer evidence before layout aggregation

Paddle currently averages line scores into text blocks and uses layout confidence for
parsed tables. Emit page-local recognition-only summaries before layout/table assembly:
character-weighted mean, character-weighted p10, minimum numeric-line score and fraction
of recognized characters in lines below 0.5. No text or images in diagnostics.
Use p10 and numeric minimum for hybrid quality routing, including preprocessing and VLM
candidate checks. Fractions are diagnostics at the explicitly recorded fixed 0.5 cutoff;
routing thresholds remain `min_ocr_confidence`. Invalid/missing evidence never proves
correctness. Regions, text completeness and probabilistic calibration remain out of scope.
Reserve `ocr.confidence.*` as provenance so old tags cannot override fresh evidence.


## Implementation notes

Page evidence lives under `ocr.confidence.page.N.*`; PDF routing remaps page-zero evidence
from single-page calls to the original page index. Escalation retains primary summaries
under `hybrid.primary.confidence.*` for diagnostics even when VLM replaces the candidate.
Missing/malformed backend recognition scores now become 0 instead of optimistic 1.0;
layout scores remain separate. Parsed-table Block.confidence retains its existing layout
meaning; recognition summaries must not be interpreted as table-parser accuracy.

These metrics are computed only over lines Paddle returns. A positive backend
`rec_score_threshold` can hide weak lines before summaries: keep it at its default 0
when using these summaries for admission. p10 can miss a weak line smaller than 10% of
recognized characters; numeric_min covers numeric lines even in that case. High confidence
cannot detect omitted text, incorrect reading order or confidently wrong digits.

Validation: 124 Paddle/hybrid/production-setup tests pass, 1 live-model test skipped.
No live calibration was performed; 0.5 is a heuristic threshold, not a probability.


## Pre-merge validation

Full `make check` and hermetic `make e2e` passed on 2026-11-11 after installing the
complete workspace. Earlier limited-environment test notes above are historical.
Live OCR accuracy and Firebat throughput remain unmeasured.
