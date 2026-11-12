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
status: done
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

## Аудит DoD (2026-11-12)

- Код влит в `main` (коммит `e0252c0` и связанные).
- `raster-preprocess-orient-deskew-contrast`: `lib-pdf/preprocess.py` реализует поворот на 90°/270°, выравнивание перекоса (deskew [-7.5°, +7.5°]) и автоконтраст; запись атрибутов `rotated_deg`, `deskewed`, `contrast_stretched` в `Document.attrs`. Проверено в `test_digital_and_preprocess.py` и `test_preprocessing.py`.
- `adaptive-dpi`: `lib-pdf/preprocess.py:adaptive_dpi` масштабирует DPI (до 300) для страниц < 540pt (A5, чеки); поддержано в `render.py`.
- `unlimited-truncation-retry`: `plugin-ocr-unlimited/engine.py` при `finish_reason != "stop"` выполняет повтор с удвоением бюджета токенов и фиксирует `retried_truncated_pages` в `Document.attrs`. Проверено в `test_truncation_retry.py`.
- `hybrid-router-calibrated`: `plugin-ocr-hybrid/router.py` калиброван на распознавание таблиц, многоколоночных макетов, битого Unicode (`is_garbled_tounicode`) и сигналов достоверности (`ocr.confidence.page.*.p10`, `.numeric_min`).
- `make-check-green`: `make check` проходит полностью (линтеры, типы, pytest, архитектурные инварианты).
- Статус: `done`.

