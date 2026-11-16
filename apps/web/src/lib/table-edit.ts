/**
 * A table corrected as a grid.
 *
 * A table block used to be edited as markup: the person who came to fix one number was shown
 * `<table><tr><td>120 000` and asked to type inside it. The stored table is data, and the
 * editor works on the data - a row is a row, a cell is a cell - and writes the markup back
 * only at the end, because markup is what the server parses on the way in (ADR-0106).
 *
 * The operations here are pure: they take rows and give rows. What the reader sees for a
 * click is decided by these rules and not by the markup, so a row that is added is a row the
 * reader can see, and a span that is clamped is clamped for a reason they can read.
 */

import type { PageTable } from '@/api/types'

import type { TableCell, TableRow } from './page-table'
import { cellColumns, tableSize } from './table'

/** A cell that is not the document's own: empty, and covering one slot. */
const BLANK: TableCell = { text: '', colspan: 1, rowspan: 1, header: false }

function cell(text: string, header: boolean): TableCell {
  return { ...BLANK, text, header }
}

/** A cell of a table the editor starts from nothing: empty, one slot, the given kind. */
export function blankCell(header = false): TableCell {
  return { ...BLANK, header }
}

/** A one-cell row: what a table built from nothing begins with. */
export function blankRow(header = false): TableRow {
  return { header, cells: [cell('', header)] }
}

/** The stored table as rows the editor can move in. Nothing is dropped: an empty row is one. */
export function editRows(table: PageTable | undefined): TableRow[] {
  return (table?.rows ?? []).map((row) => ({
    header: row.cells.every((cell) => cell.header),
    cells: row.cells.map((cell) => ({
      text: cell.text,
      colspan: cell.colspan,
      rowspan: cell.rowspan,
      header: cell.header,
    })),
  }))
}

/** The rows back in the shape the server stores, ready to be sent and to be serialized. */
export function toTable(rows: readonly TableRow[]): PageTable {
  return {
    rows: rows.map((row) => ({
      cells: row.cells.map((cell) => ({
        text: cell.text,
        colspan: cell.colspan,
        rowspan: cell.rowspan,
        header: cell.header,
        numeric: cell.numeric ?? false,
      })),
    })),
    has_header: false,
    column_aligns: [],
    column_kinds: [],
    total_rows: [],
  }
}

function withRow(rows: readonly TableRow[], at: number, row: TableRow): TableRow[] {
  const next = [...rows]
  next.splice(at, 0, row)
  return next
}

/** One cell of one row, rewritten. */
export function setCell(
  rows: readonly TableRow[],
  row: number,
  cell: number,
  text: string,
): TableRow[] {
  return rows.map((line, index) =>
    index === row
      ? { ...line, cells: line.cells.map((it, at) => (at === cell ? { ...it, text } : it)) }
      : line,
  )
}

/**
 * A row under the row the reader pointed at, as wide as that row.
 *
 * The row arrives empty and covers one slot per cell: a `rowspan` from above still reaches
 * over it, and that is the document's own grid, not something an empty row can change. Left
 * empty it is not a row at all when the page is read again - the same rule that drops the
 * blank rows OCR leaves between two tables (`pageTable`).
 */
export function addRow(rows: readonly TableRow[], at: number): TableRow[] {
  const under = rows[at]
  const width = under?.cells.length ?? rows[0]?.cells.length ?? 1
  return withRow(rows, at + 1, {
    header: false,
    cells: Array.from({ length: width }, () => ({ ...BLANK })),
  })
}

/**
 * The row is gone, and a `rowspan` that covered it is one row shorter.
 *
 * Dropping the row and leaving the span alone would draw a cell reaching over a row that no
 * longer exists: the table would grow a phantom row back as soon as it was read.
 */
export function removeRow(rows: readonly TableRow[], at: number): TableRow[] {
  if (rows.length <= 1) return [...rows]
  return rows
    .filter((_, index) => index !== at)
    .map((row, index) => ({
      ...row,
      cells: row.cells.map((cell) => {
        const last = index + cell.rowspan - 1
        // `index` is the row's place after the cut: a span that reached past the removed row
        // now covers one row less, and one that reached exactly to it stops at itself.
        const covered = at <= last && index < at
        return covered ? { ...cell, rowspan: Math.max(1, cell.rowspan - 1) } : cell
      }),
    }))
}

/**
 * A column beside the cell the reader pointed at, in every row.
 *
 * The column is a cell per row, not a grid line: a merged cell keeps its span, and the new
 * column stands beside it rather than inside it. A row longer than the row the reader
 * pointed at keeps its extra cells, which is what the document already had.
 */
export function addColumn(rows: readonly TableRow[], at: number): TableRow[] {
  return rows.map((row) => {
    const cells = [...row.cells]
    cells.splice(Math.min(at + 1, cells.length), 0, { ...BLANK })
    return { ...row, cells }
  })
}

/** The column is gone from the rows that have it; a span over it is one column narrower. */
/**
 * The column is gone from the rows that have it.
 *
 * The column is a grid track, not a cell: a merge that covers it keeps one column less, and
 * the merge that stands beside it is untouched. A cell that covered the column alone leaves -
 * there is nothing of it left to be a cell of. The last column of a table is not removed: a
 * table of no columns is not a table the parser can read back.
 */
export function removeColumn(rows: readonly TableRow[], at: number): TableRow[] {
  if (tableSize(rows).width <= 1) return rows.map((row) => ({ ...row, cells: [...row.cells] }))
  const starts = cellColumns(rows)
  return rows.map((row, index) => ({
    ...row,
    cells: row.cells.flatMap((cell, position) => {
      const column = starts[index]?.[position] ?? position
      const covers = column <= at && at < column + cell.colspan
      if (!covers) return [cell]
      return cell.colspan > 1 ? [{ ...cell, colspan: cell.colspan - 1 }] : []
    }),
  }))
}

/**
 * The first row as the table's header, or as one more row of it.
 *
 * A heading is a cell flagged `header`, and the flag is what the server writes back as `<th>`
 * and what the reader's table reads as a heading row (`hasHeaderRow`). One switch, because a
 * table has one header row: a two-level heading is a document's shape, not a mode.
 */
export function toggleHeader(rows: readonly TableRow[]): TableRow[] {
  if (rows.length === 0) return []
  const on = !rows[0]!.cells.every((cell) => cell.header)
  return rows.map((row, index) =>
    index === 0
      ? { ...row, header: on, cells: row.cells.map((cell) => ({ ...cell, header: on })) }
      : row,
  )
}

/**
 * What the reader has to know before this table can be saved, or nothing.
 *
 * An empty row is a row the reader is about to fill and a legitimate state to be in; a table
 * with nothing in it is not. The server reads `tables` back out of the markup, so markup with
 * no cells in it is not a table at all - the block would come back as text, silently, which
 * is exactly the degradation a grid is here to end (ADR-0106).
 */
export function tableProblem(rows: readonly TableRow[]): string | null {
  if (rows.length === 0) return 'В таблице не осталось строк: верните её разметку как текст.'
  if (rows.every((row) => row.cells.length === 0)) return 'В таблице не осталось столбцов.'
  if (rows.every((row) => row.cells.every((cell) => cell.text.trim() === '')))
    return 'Таблица пуста: сервер прочитает её как текст, а не как таблицу.'
  return null
}

/** A cell of the row by the index the reader sees, or nothing past its end. */
export function cellAt(
  rows: readonly TableRow[],
  row: number,
  cell: number,
): TableCell | undefined {
  return rows[row]?.cells[cell]
}
