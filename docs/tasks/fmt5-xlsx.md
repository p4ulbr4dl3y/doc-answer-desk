---
id: fmt5-xlsx
owner: arena
scope:
  - docs/tasks/fmt5-xlsx.md
  - packages/lib-office/**
depends_on: [fmt0-foundation]
status: doing
dod:
  - xlsx-dual-pass-formulas
  - xlsx-number-and-date-formatting
  - xlsx-merged-cells-spans
  - xlsx-hidden-and-block-slicing
  - make-check-green
---

# fmt5-xlsx: формулы, форматы ячеек, объединённые диапазоны и лимиты XLSX

## Цель
Реализовать двухпроходное чтение значений и формул без потери некэшированных формул,
форматирование дат, целых чисел и процентов по `number_format`, перенос `merged_cells` в
`rowspan`/`colspan`, фильтрацию скрытых листов/строк/столбцов со счётчиками и нарезку
больших таблиц с сохранением шапки.
