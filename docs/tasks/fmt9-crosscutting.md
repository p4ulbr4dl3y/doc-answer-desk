---
id: fmt9-crosscutting
owner: arena
scope:
  - docs/tasks/fmt9-crosscutting.md
  - packages/lib-office/**
  - packages/lib-storage/**
  - packages/plugin-connector-files/**
  - apps/api/**
  - apps/web/**
  - tests/**
  - docs/API.md
  - docs/CLI.md
  - docs/SECURITY.md
depends_on: [fmt3-images, fmt4-docx, fmt5-xlsx, fmt6-csv, fmt7-markdown, fmt8-txt]
status: done
dod:
  - web-office-citation-and-figure-code-view
  - pptx-and-html-direct-extractors
  - explicit-unsupported-format-diagnostics
  - docs-and-wire-vocab-synced
  - make-check-and-ui-green
---

# fmt9-crosscutting: просмотр цитат office/text в вебе, PPTX/HTML и синхронизация контрактов

## Цель
Показывать непустые `figure` (alt-текст) и ограждённые блоки кода в веб-читателе страниц и
цитат, добавить прямое безопасное извлечение `.pptx` и `.html`/`.htm` без новых внешних
зависимостей, выдавать точные ошибки `UnsupportedFormat` для ODT/RTF/EPUB/DJVU и синхронизировать
`wire.ts`, OpenAPI и документацию API/CLI/SECURITY.

## Аудит DoD (2026-11-12)

- Код влит в `main` (коммит `e0252c0` и сопутствующие).
- `web-office-citation-and-figure-code-view`: `apps/web/src/lib/document.ts` не отбрасывает `figure` с alt-текстом (отображает как `note`), блоки кода оформляет как `code`; `apps/web/src/components/blocks.tsx` рендерит `<pre><code>...</code></pre>` и `<details><summary>Примечание...</summary>...`. Проверено в `document.test.ts` (34 теста).
- `pptx-and-html-direct-extractors`: `lib-office/pptx.py` (слайды, таблицы, заметки через `defusedxml` + `check_zip_bomb`) и `lib-office/html.py` (чистый `html.parser` без выполнения JS) работают без внешних зависимостей. Проверено в `test_format_fidelity.py`.
- `explicit-unsupported-format-diagnostics`: `lib-storage/sniff.py` отдаёт типизированный `UnsupportedFormat` с подсказкой допустимых форматов для DJVU, RTF, ODT/ODS/ODP, EPUB, HEIC, SVG. Проверено в `test_format_sniff_and_images.py`.
- `docs-and-wire-vocab-synced`: `apps/web/src/lib/wire.ts` синхронизирован (`PROVENANCE_ATTRS`, `UPLOAD_MEDIA_TYPES`), `openapi.json` актуален, документация в `docs/API.md`, `docs/CLI.md`, `docs/SECURITY.md` содержит новые форматы и правила безопасности.
- `make-check-and-ui-green`: `make check` зеленый, `apps/web` (lint, typecheck, vitest 862 tests, design_check, web-boundary) полностью зеленые.
- Статус: `done`.

