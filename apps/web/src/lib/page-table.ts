import type { PageTable } from '@/api/types'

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
