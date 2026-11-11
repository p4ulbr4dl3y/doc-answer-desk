---
id: fmt1-pdf-digital
owner: arena
scope:
  - docs/tasks/fmt1-pdf-digital.md
  - packages/lib-pdf/**
  - packages/plugin-ocr-hybrid/**
depends_on: [fmt0-foundation]
status: doing
dod:
  - pdf-digital-columns-and-reading-order
  - pdf-running-headers-footers
  - pdf-dehyphen-and-ligatures
  - pdf-encrypted-error-and-annotations
  - make-check-green
---

# fmt1-pdf-digital: цифровой слой PDF без потери структуры

## Цель
Собрать прямоугольники `pdfium` в строки, абзацы и колонки с XY-cut порядком чтения,
нормализовать лигатуры и русские переносы, выделять сквозные `header`/`footer`/`page_number`,
считать аннотации/формы в `dropped_annotations` и возвращать типизированный
`PdfEncryptedError(PermanentError)` на защищённых паролем PDF.
