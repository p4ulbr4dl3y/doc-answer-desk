/**
 * How wide each column of a table stands, and which edge it stands on.
 *
 * A `<table>` with `width: 100%` divides its width evenly: the `№` column of one digit takes
 * as much room as the product's name, and the name is squeezed into the same box until it
 * wraps three lines next to emptiness (ADR-0104). The browser can measure the columns itself
 * - `table-layout: auto` already gives a column what it needs - as long as it is told which
 * columns are allowed to wrap. That is the whole rule here: a column of numbers, dates and
 * short labels is `hug` (one line, its own width), a column of prose is `flow` (wraps into
 * the room that is left).
 *
 * The alignment is the same question asked the other way: a heading cannot answer it about
 * itself ("Стоимость 1 кг" is not a number), so the column's values answer it.
 */

import { isNumericCell, type TableRow } from './page-table'

/**
 * The longest text a column may hold and still be a label rather than a sentence.
 *
 * Sixteen characters covers what a table's narrow columns actually hold: a number with its
 * unit ("120 000 руб."), a date, a heading of a column ("Стоимость 1 кг"), a row's label
 * ("Итого", "Показатель"). Anything longer is prose, and prose must wrap.
 */
export const NARROW = 16

export type ColumnKind = 'hug' | 'flow'
export type ColumnAlign = 'left' | 'right'

/** The text of the cells that stand in each column, in grid order. */
function columnTexts(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
): string[][] {
  const columns: string[][] = []
  rows.forEach((row, index) => {
    row.cells.forEach((cell, at) => {
      // A cell that spans columns is not one column's own text: counting it would widen the
      // first column of the span for a heading that belongs to all of them.
      if (cell.colspan > 1) return
      const into = (columns[starts[index]?.[at] ?? 0] ??= [])
      into.push(cell.text)
    })
  })
  return columns
}

/**
 * Whether a column hugs its content or flows.
 *
 * Every cell counts, the heading of the column included: a heading is what the column says
 * it holds, and "Стоимость 1 кг" over three-digit numbers is a label, not prose. An empty
 * cell counts for nothing - it says no width.
 */
export function columnKind(texts: readonly string[]): ColumnKind {
  const says = texts.map((text) => text.trim()).filter(Boolean)
  if (says.length === 0) return 'hug'
  return says.every((text) => text.length <= NARROW) ? 'hug' : 'flow'
}

/** Each column's kind, in grid order. `width` is the grid's width (`tableSize(rows).width`). */
export function columnKinds(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
  width: number,
): ColumnKind[] {
  const texts = columnTexts(rows, starts)
  return Array.from({ length: width }, (_, index) => columnKind(texts[index] ?? []))
}

/**
 * Which edge a column's values stand on.
 *
 * A column of numbers is a column where *every* value is one. One word among the digits moves
 * the column back to the left: `н/д` is not a word, it is a number that is not there, and the
 * heading must not travel for a value the document does not have. A heading does not vote -
 * it names the column; a merged cell votes for none of them; an empty cell says nothing.
 */
export function columnAligns(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
  width: number,
): ColumnAlign[] {
  const votes: boolean[][] = []
  rows.forEach((row, index) => {
    row.cells.forEach((cell, at) => {
      if (cell.header || cell.colspan > 1 || cell.text.trim() === '') return
      const into = (votes[starts[index]?.[at] ?? 0] ??= [])
      into.push(isNumericCell(cell.text))
    })
  })
  return Array.from({ length: width }, (_, index) => {
    const column = votes[index] ?? []
    return column.length > 0 && column.every(Boolean) ? 'right' : 'left'
  })
}
