---
id: s1-web-table-export
owner: session-1
scope:
  - apps/web/src/components/DocumentView.tsx
  - apps/web/src/lib/table.ts
  - apps/web/src/lib/table.test.ts
  - docs/tasks/s1-web-table-export.md
depends_on: [s1-web-verification-dock]
status: done
dod:
  - csv
  - tsv
  - markdown
  - escaping-tests
---

# s1-web-table-export: таблица в Excel и Markdown

## Зачем

`TableView`/`RowView`/`CellView` уже типизированы и отдаются API (`services/src/ocrrag_services/service.py:371`),
но таблицу можно только читать глазами. Люди, ради которых распознаются акты и сметы, переносят
таблицы в Excel вручную.

## Границы

- Входит: «Копировать как Markdown», «Копировать для Excel (TSV)», «Скачать CSV», «Развернуть».
- Не входит: запись обратно в документ, объединение ячеек за пределами `rowspan`/`colspan`,
  формулы, экспорт всей страницы.

## Решения

- **CSV с BOM и `;`-разделителем** для русской локали Excel; TSV - для буфера обмена.
- **`rowspan`/`colspan` разворачиваются в сетку.** Excel не знает объединений в CSV; пустые
  ячейки заполняются, иначе колонки поедут относительно видимой таблицы.
- **Экранирование проверяется тестом, а не глазами:** кавычки, `;`, табы, переводы строк внутри
  ячейки - всё, что ломает парсер.

## DoD

| DoD | Где |
|---|---|
| `csv` | `lib/table.ts`: `toCsv` - BOM, `;`, CRLF; поля с `;`, кавычкой или переводом строки в кавычках, кавычка удваивается |
| `tsv` | `toTsv` для буфера обмена: таб между ячейками, `\n` между строками; таб/перевод строки внутри ячейки в кавычках |
| `markdown` | `toMarkdown`: первая строка - заголовок, разделитель по числу колонок `tableGrid`; `\|` и `\n` → `<br>` |
| `escaping-tests` | `table.test.ts`: кавычки, `;`, табы, переводы строк, `rowspan`/`colspan`, пустая таблица |
| `ui-actions` | `DocumentView.tsx`: «Копировать как Markdown», «Копировать для Excel», «Скачать CSV», «Развернуть» для длинной таблицы |
