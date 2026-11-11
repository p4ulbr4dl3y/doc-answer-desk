---
id: fmt6-csv
owner: arena
scope:
  - docs/tasks/fmt6-csv.md
  - packages/lib-office/**
  - packages/lib-storage/**
depends_on: [fmt0-foundation]
status: doing
dod:
  - csv-encoding-chain
  - csv-header-detection-and-ragged-padding
  - csv-page-slicing-and-budget
  - make-check-green
---

# fmt6-csv: кодировки, определение шапки, рваные строки и пагинация CSV

## Цель
Поддержать UTF-8/16/32, CP1251, KOI8-R и Latin-1 с записью `encoding` и `delimiter` в
`Document.attrs`, честное определение наличия шапки, выравнивание рваных строк и нарезку
крупных CSV по страницам с повтором шапки.
