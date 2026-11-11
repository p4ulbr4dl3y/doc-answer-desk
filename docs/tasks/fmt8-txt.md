---
id: fmt8-txt
owner: arena
scope:
  - docs/tasks/fmt8-txt.md
  - packages/lib-office/**
  - packages/lib-storage/**
depends_on: [fmt0-foundation, fmt6-csv]
status: doing
dod:
  - txt-utf16-utf32-cyrillic-decoding
  - txt-conservative-headings-and-lists
  - sniff-utf16-and-cyrillic-text
  - make-check-green
---

# fmt8-txt: декодирование UTF-16/32 и кириллицы + консервативная структура TXT

## Цель
Переиспользовать общий детектор кодировок в TXT и `sniff_media_type` (включая UTF-16/32 BOM
и однобайтовую кириллицу для текстовых файлов) и выделять однозначные заголовки и списки.
