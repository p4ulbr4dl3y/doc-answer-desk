import type { PageTable } from '@/api/types'

import { cellColumns } from './table'
import { isNumericCell } from './number'

// The rule for "this cell is a number" lives in `number.ts` and is re-exported here: the
// table on screen and the workbook it downloads must not be able to disagree about which
// cells are numbers (ADR-0100).
export { isNumericCell }

/**
 * A stored table as the screen draws it.
 *
 * OCR gives a cell its text, its span and whether it was a header; a `rowspan` is declared
 * on the cell that owns the area, and the rows below it simply carry no cell of their own
 * (ADR-0031). The screen draws what was declared - the spans are real `colspan`/`rowspan`
 * attributes - so the only decisions here are a reader's: a cell that ran over a line is one
 * value, and a row of nothing is not a row.
 *
 * It lives apart from `document.ts` because it is the one part of reading a page that is
 * about tables alone, and it is the part a defect about tables changes.
 */
export type TableCell = {
  text: string
  colspan: number
  rowspan: number
  header: boolean
  numeric?: boolean
}

export type TableRow = { cells: TableCell[]; header: boolean }

export type TableLayoutMeta = {
  hasHeader?: boolean
  columnAligns?: readonly ('left' | 'right')[]
  columnKinds?: readonly ('hug' | 'flow')[]
  slackColumn?: number | null
  totalRows?: readonly number[]
}

export function tableMeta(
  source:
    | {
        has_header?: boolean
        column_aligns?: readonly ('left' | 'right')[]
        column_kinds?: readonly ('hug' | 'flow')[]
        slack_column?: number | null
        total_rows?: readonly number[]
      }
    | null
    | undefined,
): TableLayoutMeta | undefined {
  if (!source) return undefined
  const aligns = source.column_aligns ?? []
  const kinds = source.column_kinds ?? []
  const totals = source.total_rows ?? []
  const hasHeader = source.has_header ?? false
  if (
    aligns.length === 0 &&
    kinds.length === 0 &&
    totals.length === 0 &&
    !hasHeader &&
    source.slack_column == null
  ) {
    return undefined
  }
  return {
    hasHeader,
    columnAligns: aligns,
    columnKinds: kinds,
    slackColumn: source.slack_column ?? null,
    totalRows: totals,
  }
}

/**
 * Whether the first row is the table's header.
 *
 * The flags come first: a first row of `<th>` is a header even when its corner is empty or
 * its last cell was left over by an OCR row. The rule used to end there, and an OCR engine
 * writes `<td>` for every cell it makes - so a смета whose first row reads `№`, `Продукт`,
 * `Стоимость 1 кг`, `Количество кг`, `Всего руб.` was drawn without a single `<th>`: the
 * labels scrolled away with the rows they name, and the heading of a column of numbers stood
 * at the left edge while its numbers stood at the right (ADR-0104).
 *
 * So the first row is also read as labels when the columns under it say values: a row that
 * holds a number is a row of the table, and a column of words has no values to name - a
 * table of names is a table without a header, whatever its first row says.
 */
export function hasHeaderRow(rows: readonly TableRow[]): boolean {
  const first = rows[0]
  if (!first || rows.length < 2) return false
  // The row below decides where the header ends, not whether there is one. A first row of
  // `<th>` over a body is a header even when its last cell is the empty corner; two flagged
  // rows in a row are the first row of a two-level header, and the second one is body.
  if (first.cells.some((cell) => cell.header)) return true
  return namesColumns(rows)
}

/**
 * Whether the first row names columns that hold values, with no cell of it flagged.
 *
 * A column is named when the label says a word and every cell under it that says anything
 * says a value: `Стоимость 1 кг` over `228`, `43`, `56` is a label, and `Продукт` over
 * `Сыр`, `Яблоки` is the first cell of a column of words. One column of values is enough -
 * a table's first column is often all labels (`Показатель`) beside a column of numbers.
 */
function namesColumns(rows: readonly TableRow[]): boolean {
  const first = rows[0]
  if (!first) return false
  const says = first.cells.filter((cell) => cell.text.trim() !== '')
  if (says.length === 0) return false
  if (says.some((cell) => isNumericCell(cell.text))) return false

  const starts = cellColumns(rows)
  const named = new Set<number>()
  first.cells.forEach((cell, at) => {
    if (cell.text.trim() === '') return
    const column = starts[0]?.[at] ?? at
    for (let step = 0; step < cell.colspan; step += 1) named.add(column + step)
  })

  /** Columns whose every non-empty cell below the first row is a value. */
  const values = new Map<number, boolean>()
  rows.slice(1).forEach((row, index) => {
    row.cells.forEach((cell, at) => {
      if (cell.text.trim() === '') return
      const column = starts[index + 1]?.[at] ?? at
      const value = isNumericCell(cell.text)
      for (let step = 0; step < cell.colspan; step += 1) {
        const into = column + step
        values.set(into, (values.get(into) ?? true) && value)
      }
    })
  })

  return [...named].some((column) => values.get(column) === true)
}

/**
 * Which axis a header cell labels.
 *
 * A `<th>` in the first row labels a column; one that begins a later row labels that row -
 * the "Показатель | 2025 | 2026" shape, where the corner is empty and every following row
 * starts with a label. `scope="col"` on a row label is markup that lies to a screen reader.
 */
export function scopeOf(
  cell: TableCell,
  rowIndex: number,
  columnIndex: number,
): 'col' | 'row' | undefined {
  if (!cell.header) return undefined
  if (rowIndex === 0) return 'col'
  if (columnIndex === 0) return 'row'
  return undefined
}

/** A cell's text with the marks of a line break settled: `,` never floats off its word. */
function cellLine(text: string): string {
  return text
    .split('\n')
    .map((line) => line.replace(/[ \t]+([,.;:!?])/g, '$1').trimEnd())
    .join('\n')
    .trim()
}

/** Cell text arrives normalized from the core: unescaped, tag-free, one line per `<br/>`. */
export function pageTable(table: PageTable): TableRow[] {
  const rows: TableRow[] = []
  for (const row of table.rows) {
    const cells = row.cells.map((cell) => ({
      text: cellLine(cell.text),
      colspan: cell.colspan,
      rowspan: cell.rowspan,
      header: cell.header,
      ...(cell.numeric !== undefined ? { numeric: cell.numeric } : {}),
    }))
    if (cells.every((cell) => cell.text === '')) continue
    rows.push({ cells, header: cells.every((cell) => cell.header) })
  }
  return rows
}

/** The table without its header row, and the header row itself (empty when there is none). */
export function splitHeader(
  rows: readonly TableRow[],
  serverHasHeader?: boolean,
): {
  header: TableRow | undefined
  body: TableRow[]
} {
  const headed = serverHasHeader !== undefined ? serverHasHeader : hasHeaderRow(rows)
  return headed && rows.length > 0
    ? { header: rows[0], body: rows.slice(1) }
    : { header: undefined, body: [...rows] }
}

/**
 * The rows a fragment of a table shows, as the preview draws them (ADR-0118).
 *
 * The wire sends a window — the table's heading, the rows a window of text covered, and where
 * they stood — and the preview takes rows. The heading becomes the first row and is flagged
 * as one, because `hasHeaderRow` reads the flag and a grid without it prints numbers under
 * nothing. A window with no rows is not a table: `[]`, and the caller keeps the text it has
 * instead of drawing an empty box.
 *
 * Empty cells are dropped from the end of a row, not from its middle: a row `Сыр ·  · 228`
 * has an empty second cell, and removing it would move `228` under `Кол-во`.
 */
export function windowRows(window: {
  header: readonly string[]
  rows: readonly (readonly string[])[]
  numeric_cells?: readonly (readonly boolean[])[]
}): TableRow[] {
  const rows: TableRow[] = []
  if (window.header.length > 0) {
    rows.push({
      header: true,
      cells: window.header.map((text) => ({ text, colspan: 1, rowspan: 1, header: true })),
    })
  }
  window.rows.forEach((row, rowIndex) => {
    if (row.length === 0) return
    if (row.every((text) => text.trim() === '')) return
    const flags = window.numeric_cells?.[rowIndex]
    rows.push({
      header: false,
      cells: row.map((text, colIndex) => ({
        text,
        colspan: 1,
        rowspan: 1,
        header: false,
        ...(flags?.[colIndex] !== undefined ? { numeric: flags[colIndex] } : {}),
      })),
    })
  })
  return rows
}
