---
id: s1-ocr-hybrid
owner: session-1
scope:
  - docs/tasks/s1-ocr-hybrid.md
  - packages/lib-pdf/**
  - packages/plugin-ocr-hybrid/**
  - pyproject.toml
  - uv.lock
depends_on: [s1-ocr-paddle, s1-ocr-unlimited]
status: done
dod:
  - hybrid-plugin-passes-ocr-conformance
  - digital-pdf-bypasses-ocr
  - scan-routes-fast-or-vlm
  - make-check-green
---

# s1-ocr-hybrid: Production Hybrid OCR Router

## Цель
Создать плагин `packages/plugin-ocr-hybrid`, маршрутизирующий документы между тремя путями:
1. Native Digital PDF: прямое извлечение текста и геометрии без растеризации и инференса.
2. Fast OCR (`PaddleOcr`): быстрый легковесный CPU OCR для простого текста и сканов.
3. VLM OCR (`UnlimitedOcr`): тяжелый точный multimodal OCR для сложных страниц с таблицами и многоколоночной версткой.

## Архитектура
- Плагин реализует порт `ocr@2` (`OcrEngine`).
- Не импортирует другие плагины напрямую (ARCH003): поддвижки инжектируются через `__init__` (для тестов) или загружаются динамически через `entry_points(group="ocrrag.ocr")` в `setup()`.
- Библиотека `ocrrag-lib-pdf` расширяется потокобезопасной функцией `extract_page_text`.

## DoD
- Conformance `check_ocr` зелёный.
- Юнит-тесты на роутер (digital bypass, simple scan -> fast, table scan -> VLM).
- Тесты настроек `HybridSettings`.
- `make check` зелёный.
