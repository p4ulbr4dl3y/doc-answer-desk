---
id: s1-ideal-chunker
owner: session-1
scope:
  - packages/plugin-chunker-layout/**
  - packages/lib-layout/**
  - packages/core/src/ocrrag_core/conformance/chunker.py
  - packages/core/src/ocrrag_core/testing/__init__.py
  - configs/pipeline/**
  - scripts/size_baseline.json
  - docs/tasks/s1-ideal-chunker.md
depends_on: [s1-core]
status: doing
dod:
  - chunker-markup-and-tables
  - chunker-dehyphen-and-sentences
  - chunker-dual-budget
  - reading-order-column-aware
  - make-check-green
---

# s1-ideal-chunker: идеальный чанкер

## Цель
Устранить дефекты разметки таблиц и текста, добавить поддержку `Block.tables` (`TableData`),
русскую дегифенацию и сплит по предложениям, защиту комбинирующих символов, колоночно-ориентированный
порядок чтения и устойчивость к `bbox=None`.

## DoD
- [x] Фикс потери `<` в формулах и стрелках
- [x] Поддержка `Block.tables` (`TableData`)
- [x] Регистронезависимость тегов таблиц
- [x] Границы ячеек в `_row_key` (`<td>12</td><td>34</td>` != `<td>1</td><td>234</td>`)
- [x] Сохранение `</thead><tbody>` в `_repeated_header`
- [x] Извлечение `<caption>` в `_split_table`
- [x] Межстраничный перенос шапки таблицы
- [x] Русская дегифенация и сплит по предложениям
- [x] Защита combining Unicode символов
- [x] Слияние коротких промежуточных чанков (`min_tokens`)
- [x] Двойной бюджет (`max_chars` + `max_tokens`), `respect_layout`, $O(N)$ упаковка
- [x] Колоночно-осведомленный `_merge_by_position` и частичный `bbox=None` в `reading_order`
- [x] Conformance: `chunk.block_ids` не пустой
