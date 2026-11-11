---
id: fmt4-docx
owner: arena
scope:
  - docs/tasks/fmt4-docx.md
  - packages/lib-office/**
depends_on: [fmt0-foundation]
status: doing
dod:
  - docx-styleid-and-ru-styles
  - docx-headers-footers-footnotes-links-figures
  - docx-rowspan-colspan-nested-tables
  - docx-sections-and-loss-counters
  - make-check-green
---

# fmt4-docx: полное извлечение структуры DOCX

## Цель
Поддержать стили по `styleId` и русским именам, уровни и нумерацию списков, колонтитулы,
сноски и концевые сноски, URL гиперссылок, alt-текст иллюстраций (`figure`), текстовые поля,
таблицы с `rowspan`/`colspan` (`gridSpan`/`vMerge`) и вложенными таблицами, разбиение по
секциям/разрывам страниц и счётчики отброшенных комментариев/правок/изображений.
