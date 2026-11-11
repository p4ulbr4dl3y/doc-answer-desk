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
status: doing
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
