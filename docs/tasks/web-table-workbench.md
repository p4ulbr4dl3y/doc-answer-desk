---
id: web-table-workbench
owner: session-web
scope:
  - apps/web/src/components/DocumentTable.tsx
  - apps/web/src/components/DocumentTable.test.tsx
  - apps/web/src/components/CellPick.tsx
  - apps/web/src/components/BlockRow.tsx
  - apps/web/src/components/TableEditor.tsx
  - apps/web/src/components/TableEditor.test.tsx
  - apps/web/src/components/DocumentView.test.tsx
  - apps/web/src/components/PageEditor.tsx
  - apps/web/src/components/PageEditor.test.tsx
  - apps/web/src/lib/table.ts
  - apps/web/src/lib/table.test.ts
  - apps/web/src/lib/table-fit.ts
  - apps/web/src/lib/table-fit.test.ts
  - apps/web/src/lib/table-cell.ts
  - apps/web/src/lib/table-cell.test.ts
  - apps/web/src/lib/table-edit.ts
  - apps/web/src/lib/table-edit.test.ts
  - apps/web/src/lib/table-markup.ts
  - apps/web/src/lib/table-markup.test.ts
  - apps/web/src/lib/table-slice.ts
  - apps/web/src/lib/table-slice.test.ts
  - apps/web/src/lib/corrections.ts
  - apps/web/src/styles.css
  - docs/DESIGN.md
  - docs/ADR_INDEX.md
  - docs/adr/0104-a-table-is-read-by-its-columns.md
  - docs/adr/0105-a-merge-is-repeated-in-the-file.md
  - docs/adr/0106-a-table-is-corrected-as-a-grid.md
  - docs/tasks/web-table-workbench.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [s1-web-table-export]
status: review
dod:
  - reading-comfort-regression-covered
  - merge-repeated-in-every-format
  - table-corrected-as-a-grid
  - ui-check-green
---

# web-table-workbench: таблицу удобно читать, унести и исправить

## Зачем

Таблицу документа сегодня можно прочитать, найти, выбрать в ней ячейку и унести файлом —
и всё же работать с ней неудобно (`docs/adr/0104` — `0106`):

1. **Пять равных полос.** `width: 100%` делит ширину поровну: колонка `№` шириной в одну
   цифру занимает столько же, сколько название продукта, и название переносится на три
   строки рядом с пустотой.
2. **Шапка стоит не над своими цифрами.** Выравнивание шапки считается по её собственному
   тексту: «Стоимость 1 кг» — не число, поэтому подпись прижата влево, а её деньги — вправо.
3. **Объединённая ячейка теряется в файле.** CSV/TSV/Markdown раскрывают merge в пустой
   слот, и вертикальная метка строки доезжает до Excel ровно в первой строке.
4. **Унести можно всё или одну ячейку.** Строку и столбец приходится выделять мышью.
5. **Ячейку нельзя исправить как ячейку.** Правка таблицы — это `<table><tr><td>` в
   textarea редактора страницы: одна цифра чинится разметкой руками.

## Границы

- Входит: ширины и выравнивание колонок по содержимому, строка под курсором, строка итога;
  повтор merge в CSV/TSV/Markdown; копия строки и столбца; правка таблицы сеткой.
- Не входит: сортировка, фильтр и сумма на экране (просмотрщик показывает документ, а не
  считает его — арифметика живёт в Excel, куда таблица и уносится); правка структуры в
  разметке, которой сервер не знает (`rowspan`/`colspan` остаются объявленными атрибутами).
- Контракт не меняется: `tables` на проводе — данные для чтения, а правка едет разметкой
  (`PageLayoutRequest.text`), из которой сервер сам собирает `tables`
  (`apps/web/src/lib/corrections.ts:245`, `services/src/ocrrag_services/page_views.py:111`).

## Решения

- **Ширина колонки — функция её содержимого** (`lib/table-fit.ts`): колонка коротких
  значений `hug` (одна строка, браузер меряет её сам), колонка длинных `flow` (прозрачно
  переносится). Раскладка — обычная (`table-layout: auto`), а не `fixed`: в `fixed` ширина
  из `colgroup` — приказ, и «обнимающая» колонка получает ровно 1%.
- **Край колонки решают значения, а не подпись** (`columnAligns`): шапка встаёт над своими
  цифрами, а «н/д» среди чисел возвращает колонку влево — это отсутствующее число, не слово.
- **Merge повторяется в файле** (`lib/table.ts`): ячейка, накрывающая слот, отдаёт в него
  свой текст. Excel-книга по-прежнему объединяет ячейку настоящим merge (`lib/xlsx.ts`).
- **Сетка правки — вид разметки, а не второй формат** (`lib/table-edit.ts`): сетка читает
  те же `TableRow`, что и просмотрщик, и пишет обратно ту разметку, из которой core собирает
  `TableData` (`packages/core/src/ocrrag_core/tables.py`). Одна ячейка — один `<td>`.

## DoD

- `apps/web` зелёный: 118 файлов, 1049 тестов; новый код покрыт тестами (`table-fit`,
  `table-cell`, `table-edit`, `table-markup`, `table-slice`, `TableEditor`,
  `DocumentTable`, `PageEditor`), старые табличные тесты обновлены там, где решение
  изменилось.
- `make ui-check` (design, web-size, web-boundary, lint, types, tests, build) зелёный.
- Каждое решение записано ADR (`0104`, `0105`, `0106`) и абзацем в `docs/DESIGN.md`.

## Что сделано

- **Чтение по колонкам** (`0104`): `lib/table-fit.ts` (`columnKinds`, `columnAligns`,
  `slackColumn`) + `cellText`/`headerClass`/`isTotalRow`/`totalClass` в `lib/table-cell.ts`;
  раскладка остаётся `auto`, обнимающая колонка — `whitespace-nowrap`; `.row-track` в
  `styles.css`. Коробка таблицы равна мере текста (`w-full`), излишек забирает колонка слов,
  а шапка читается и там, где движок не отметил ни одной ячейки (`hasHeaderRow`).
- **Файл со стола** (`0100`): `lib/table-file.ts` (`downloadCsv`, `downloadXlsx`) — имя книги
  берётся из той же подписи, что читает экран; `arrowKey` переехал в `lib/table-pick.ts`.
- **Merge повторяется в файле** (`0105`): `spreadGrid` в `lib/table.ts` для CSV/TSV/Markdown
  (`xlsx` по-прежнему пишет настоящий merge), `lib/table-slice.ts` (`rowSlice`,
  `columnSlice`) и три размера копии в `CellPick`.
- **Меню таблицы не режется колонкой** (`0098`/DESIGN §10): действия таблицы рисуются на
  уровне документа с измеренным сдвигом (`panelShift`), потому что колонка «Скан и текст»
  прокручивается и обрезала панель по своему ребру.
- **Чтение и правка — два разных текста** (`0098`): карточка блока на скане
  (`components/PinnedBlock.tsx`) правит `text`, читает `text_plain`, а таблицу правит той же
  сеткой с шириной таблицы. Раньше поле держало `blockReads`, и «Сохранить» возвращало
  таблицу в документ абзацем с палками.
- **Правка сеткой** (`0106`): `lib/table-edit.ts`, `lib/table-markup.ts`,
  `components/TableEditor.tsx`, `components/BlockRow.tsx`, `setTable` в `lib/corrections.ts`.
  Контракт не менялся: сервер собирает `tables` разбором `text`, и сетка пишет обе
  половины блока одним действием.
