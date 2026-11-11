---
id: fmt2-pdf-scan
owner: arena
scope:
  - docs/tasks/fmt2-pdf-scan.md
  - packages/lib-pdf/**
  - packages/plugin-ocr-unlimited/**
  - packages/plugin-ocr-paddle/**
  - packages/plugin-ocr-hybrid/**
depends_on: [fmt0-foundation, fmt1-pdf-digital]
status: doing
dod:
  - raster-preprocess-orient-deskew-contrast
  - adaptive-dpi
  - unlimited-truncation-retry
  - hybrid-router-calibrated
  - make-check-green
---

# fmt2-pdf-scan: предобработка сканов, адаптивный DPI и ретрай усечения VLM

## Цель
Добавить опциональную предобработку растра в `lib-pdf` (квадрантная ориентация, deskew,
автоконтраст, адаптивный DPI для мелких страниц) с записью в `Document.attrs`, реализовать
однократный повтор с увеличенным `max_tokens` при `finish_reason != "stop"` в
`plugin-ocr-unlimited` и откалибровать роутер `plugin-ocr-hybrid`.
