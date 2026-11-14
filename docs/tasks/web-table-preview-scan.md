---
id: web-table-preview-scan
owner: session-web
scope:
  - apps/web/src/components/TablePreview.tsx
  - apps/web/src/components/TablePreview.test.tsx
  - apps/web/src/components/BlockTooltip.tsx
  - apps/web/src/components/BlockTooltip.test.tsx
  - apps/web/src/components/ScanPage.tsx
  - apps/web/src/components/ScanPage.test.tsx
  - docs/tasks/web-table-preview-scan.md
depends_on: [web-table-workbench]
status: review
dod:
  - tooltip-on-table-is-a-grid
  - unparsed-table-stays-text
  - scan-page-does-not-grow
  - ui-gates-no-new-failures
---

# web-table-preview-scan: тултип блока на скане читает таблицу её колонками

## Зачем

Наведение на блок таблицы в режиме «скан» печатает строки её плоского текста
(`| 1 · Сыр · 228 · 1 · 228`). Рядом, по щелчку, та же таблица открывается сеткой
(ADR-0106) — два ответа на один вопрос, и до щелчка ответ хуже: по строке не видно, какое
число под какой колонкой. Задача скана — сверить распознанное с картинкой, а сверять
построчно текст против изображения таблицы нельзя.

ADR-0112: три поверхности (скан, поиск, цитата) читают таблицу её колонками. Эта задача —
скан. Провод менять не надо: `BlockResponse.tables` уже приезжает вместе с блоком.

## Границы

- Входит: `TablePreview` (общий компонент превью), тултип на блоке таблицы, тесты.
- Не входит: страница документа (`DocumentTable` остаётся как есть), строка поиска и окно
  цитаты (задача `web-table-row-wire`), сервер.

## Шаги

1. `TablePreview.tsx` — новый компонент, один на превью таблицы:

   ```tsx
   TablePreview({ rows, query, max = 6, className }: {
     rows: readonly TableRow[]   // тип из `@/lib/document`
     query?: string              // подсветка совпадения в ячейках
     max?: number                // строк тела до «ещё N строк»
   })
   ```

   - шапку/тело делит `splitHeader(rows)` (`lib/page-table.ts`);
   - классы ячеек — из `lib/table-cell.ts` (`headerClass`, `numericClass`, `totalClass`,
     `cellText`, `isTotalRow`, `captionOf`), не свои: страница и превью должны выглядеть
     одной таблицей (ADR-0104);
   - подсветка — `Text` из `./Marker` с `query`, как в `DocumentTable`;
   - шапка — `<thead>` с `<th scope>`, тело — `<tbody>`; `max` считает строки тела,
     остаток печатается словами: «ещё N строк»;
   - никаких контролов, меню и выделения ячеек: это превью.
2. `BlockTooltip` принимает блок, а не три поля:

   ```tsx
   BlockTooltip({ block, at }: { block: PageBlock; at: { x: number; y: number } })
   ```

   `BlockTooltip` сам зовёт `blockReads(block)`, `blockHead(block)` и, если
   `block.type === 'table' && block.tables.length > 0`, рисует `TablePreview` из
   `pageTable(block.tables[0])`. Подпись сверху говорит размеры: тип блока и
   «N колонок · M строк» (колонки — по самому широкому ряду сетки).
   Для таблицы тултип шире: `max-w-[min(92vw,36rem)]` вместо `max-w-sm`, ячейки
   `whitespace-nowrap`; для остальных блоков ширина прежняя.
3. `ScanPage.tsx` передаёт `block={hovered}` вместо `text/type/head`. Файл в baseline
   `scripts/web_size_baseline.json` (486 строк), поэтому он **не растёт**: после правки
   строк должно быть не больше, чем было (импорт `blockHead/blockReads` уходит из него).
   Если строк стало больше — переносить логику в `BlockTooltip`, а не в `ScanPage`.
4. Тесты:
   - `TablePreview.test.tsx`: шапка рисуется `<th>`, числа вправо, итог отбит, `max`
     обрезает и называет остаток, `query` подсвечивает ячейку;
   - `BlockTooltip.test.tsx`: блок таблицы с `tables` даёт `<table>` и не печатает `| `;
     блок таблицы без `tables` даёт текст (граница ADR-0112); абзац даёт текст и прежнюю
     ширину;
   - `ScanPage.test.tsx`: наведение на блок таблицы показывает сетку.

## Гейты

Локальный baseline `main` не зелёный (чужие долги, ниже); работа принимается по правилу
«ни одной новой ошибки»:

```
cd apps/web
npx tsc --noEmit            # сверять с тремя известными ошибками baseline
npx vitest run src/components/TablePreview.test.tsx src/components/BlockTooltip.test.tsx src/components/ScanPage.test.tsx
npx eslint src/components/TablePreview.tsx src/components/BlockTooltip.tsx src/components/ScanPage.tsx
npx prettier --check src/components/TablePreview.tsx src/components/BlockTooltip.tsx src/components/ScanPage.tsx
cd ../.. && uv run python scripts/design_check.py
uv run python scripts/web_size_check.py     # ScanPage не вырос, новых записей нет
```

## DoD

- Тултип на разобранной таблице — `<table>` с шапкой и строками, без метки `| `.
- Таблица без `tables` и любой другой блок — текст, как раньше.
- `ScanPage.tsx` не длиннее 486 строк; `scripts/web_size_baseline.json` не менялся.
- Новые тесты зелёные, новых ошибок `tsc`/`vitest`/`eslint` нет.

## Что вышло

Карточка была написана до фазы 1 и закрыта ею: `BlockTooltip` рисует `TablePreview` из
`block.tables[0]`, `ScanPage` передаёт `block={hovered}` и держится на 481 строке (baseline
481), подпись «N колонок · M строк» на месте, fallback на текст работает. Отдельно
дорабатывать было нечего.

**Что я всё-таки добавил — доказательство, что D8 мёртв.** План говорил «эта задача влита
с дефектом D8», и ни один тест этого не опровергал: восемь колонок в тултипе никто не
проверял. Два новых теста в `BlockTooltip.test.tsx`:

1. подпись считает восемь колонок и две строки тела;
2. при тесной коробке (560 из 900) превью переходит в записи — `data-mode="pairs"` и одна
   карточка на строку, а не сетка с наложением.

### Что я нашёл по дороге, а не придумал

- **Тултип — портал.** `container` из `render()` пуст, искать надо в `document`. Первая
  версия теста искала в контейнере и падала на пустой строке.
- **`plural` рвёт подпись на элементы.** `getByText('8 колонок')` не находит: текст собран
  из нескольких узлов. Сверять надо `textContent`.
- **`hasHeaderRow` — эвристика, а не флаг.** Смета без `header: true` всё равно читается
  как имеющая шапку: `Цена, руб.` над числами — это имя колонки. Значит подпись честно
  говорит «2 строки», а не «3». Мой первый тест ждал три и был неправ.

### Открытое

Скриншота тултипа нет (Chromium в песочнице нет). Переход в записи проверен заглушками
ширины, как и в фазе 1; пиксели остаются за макетом.
