import type { PageTable } from '@/api/types'

// The rule for "this cell is a number" lives in `number.ts` and is re-exported here: the
// table on screen and the workbook it downloads must not be able to disagree about which
// cells are numbers (ADR-0100).
export { isNumericCell } from './number'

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
export type TableCell = { text: string; colspan: number; rowspan: number; header: boolean }

export type TableRow = { cells: TableCell[]; header: boolean }

/**
 * Whether the first row is the table's header.
 *
 * It used to be "every cell of the first row is a `<th>`", and one empty cell - the empty
 * corner of a table whose first column is labels, or the trailing cell an OCR row leaves -
 * turned the whole header off: no `<th>` in the markup at all, and the header row drawn as
 * an ordinary row of data. A table has a header when its first row has header cells and the
 * row under it is not one; that is what the stored flags actually say.
 */
export function hasHeaderRow(rows: readonly TableRow[]): boolean {
  const first = rows[0]
  if (!first || rows.length < 2) return false
  const marked = first.cells.filter((cell) => cell.header).length
  if (marked === 0) return false
  // The row below decides where the header ends, not whether there is one. A first row of
  // `<th>` over a body is a header even when its last cell is the empty corner; two flagged
  // rows in a row are the first row of a two-level header, and the second one is body.
  return true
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
    }))
    if (cells.every((cell) => cell.text === '')) continue
    rows.push({ cells, header: cells.every((cell) => cell.header) })
  }
  return rows
}

/** The table without its header row, and the header row itself (empty when there is none). */
export function splitHeader(rows: readonly TableRow[]): {
  header: TableRow | undefined
  body: TableRow[]
} {
  return hasHeaderRow(rows)
    ? { header: rows[0], body: rows.slice(1) }
    : { header: undefined, body: [...rows] }
}
