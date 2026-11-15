---
id: ocr-scan-preprocessing
owner: arena
scope: [packages/plugin-ocr-hybrid/**]
depends_on: [ocr-hybrid-page-safety, ocr-ingest-quality-gate]
status: done
dod: [unit-preprocessing, conformance-ocr, docs-check]
---

# Conservative scan preprocessing retry

> **Закрыто удалением.** Прод ни разу не включал `preprocess_scans: true`: гибридный OCR
> и так рендерит страницы сам и решает по покрытию (`raster_coverage_reason`), а второй
> фото-проход давал нулевую дельту при втором вызове модели. Вместе с полем удалены
> `lib-pdf/preprocess.py`, `PreprocessReport` и событие `preprocess` в отчёте плагина
> (ADR-0115). Текст ниже — исходная постановка, оставленная как запись.

Replace unconditional destructive PDF preprocessing with one optional photometric retry
of a low-quality OCR result. Original input is always read first. Apply to PDF page PNGs
and standalone images uniformly. Keep geometry unchanged: disable heuristic orientation
and deskew until inverse transforms are supported. Do not binarize, denoise, upscale or
use generative reconstruction. No new dependencies or port changes.

`preprocess_scans: true` enables a bounded contrast-only retry after a basic quality
failure. Clean results and no-op transforms incur no second model call. Candidate must
pass quality/length/table checks. Original numeric tokens may not disappear/change
silently. Numeric conflict remains `needs_review` even after VLM escalation. Missing
numbers cannot be invented as a correctness guarantee; this is a conservative token
check, not validation of values against their table headers. Retry errors preserve the
previous candidate. VLM still receives the untouched original page, not processed bytes.

This slice does not implement semantic orientation, perspective correction, blur/coverage
classification, manual review UI or live accuracy/throughput evaluation. Defaults remain
opt-in until corpus calibration. Existing `preprocess_scans` semantics intentionally change
from unconditional transform to original-first retry; nested engine preprocessing must
be disabled by the operator when original-first comparison is required end to end.


## Diagnostics and validation

`hybrid.preprocess` records `no_change`, `decode_failed` or `contrast_retry`.
`hybrid.preprocess.selected` describes the selected primary-engine candidate (`original`
or `contrast`); `hybrid.route` describes the final engine. Validation failures appear in
`hybrid.preprocess.validation`. PDF copies these under `hybrid.page.N.*`.
Only a class name, never the exception text or recognized values, is recorded on retry
errors. Number-preservation checks apply to VLM replacements even when preprocessing is off.
Numbers added where the original found none are allowed; this is not proof of accuracy.
The existing percentile-based contrast heuristic does not detect every washed-out scan.

- 56 hybrid/production setup tests pass, including 14 preprocessing tests.
- 325 core tests pass excluding workspace-entry-point configuration tests.
- Targeted Pyright, Ruff, architecture and size checks pass.
- No live OCR model/corpus evaluation or full `make check` is claimed.


## Pre-merge validation

Full `make check` and hermetic `make e2e` passed on 2026-11-11 after installing the
complete workspace. Earlier limited-environment test notes above are historical.
Live OCR accuracy and Firebat throughput remain unmeasured.
