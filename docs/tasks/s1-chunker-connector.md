---
id: s1-chunker-connector
owner: session-1
scope:
  - packages/plugin-chunker-layout/**
  - packages/plugin-connector-files/**
  - docs/tasks/s1-chunker-connector.md
depends_on: [s1-core, s1-ocr-unlimited]
status: done
dod:
  - conformance-chunker-and-connector-green
  - boilerplate-dropped
  - exact-token-counting
  - make-check-green
---

# s1-chunker-connector: блочный чанкер и файловый коннектор

## Цель
Два маленьких плагина, без которых ingest не запускается на папке файлов.

## chunker-layout
- выбрасывает `header`/`footer`/`page_number` (список настраиваемый);
- склеивает блоки до `max_tokens` с `overlap`, короткий хвост приклеивает к предыдущему чанку;
- таблицу не режет по середине;
- токены считает токенайзером giga (`tokenizers`), fallback `chars/4`;
- `id` стабильный, `page_from/page_to`, `block_ids` заполнены.

## connector-files
- `root` + glob-паттерны, детерминированный порядок, hidden/.git игнорируются;
- media_type по суффиксу, `content_hash=sha256`, path traversal -> `ConfigError`.

## DoD
`check_chunker` и `check_connector` зелёные, реальные страницы корпуса дают осмысленные чанки,
`make check` зелёный.

## Итог

Закрыто 2026-11-12: оба плагина в `main`, `check_chunker`/`check_connector` зелёные.
Дальнейшее развитие чанкера (таблицы, границы ячеек, межстраничные шапки, дегифенация)
вынесено в `s1-ideal-chunker`, который поглощает этот таск.
