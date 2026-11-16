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

import { hasHeaderRow, isNumericCell, type TableRow } from './page-table'
import { isTotalRow } from './table-cell'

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
 * Which column takes the room the others do not need, or `null` when nobody should.
 *
 * The table fills the text it stands in (`width: 100%`), and a column that hugs its content
 * cannot use the surplus: a digit does not get wider. Left to itself the browser hands the
 * surplus to every hugging column in proportion to what it holds, so the widest column of
 * numbers takes the most of it and a heading ends up four hundred pixels from its own
 * value. So one column is named instead: the one with the most to say in words.
 *
 * Counted by cells, not by length: a heading is one word over four numbers, and a column of
 * names is four words with one heading. The names take the room; the numbers keep their own
 * width and stay under their heading. `null` is a table that says nothing in words at all -
 * a grid of numbers. Then the surplus is spread, which for a grid of numbers is as good as
 * it gets: there is no column the extra width would tell the reader anything in.
 */
export function slackColumn(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
  width: number,
): number | null {
  const texts = columnTexts(rows, starts)
  const words = Array.from({ length: width }, () => 0)
  rows.forEach((row, index) => {
    row.cells.forEach((cell, at) => {
      if (cell.colspan > 1 || cell.text.trim() === '') return
      const column = starts[index]?.[at] ?? 0
      if (!isNumericCell(cell.text)) words[column] = (words[column] ?? 0) + 1
    })
  })
  const longest = (index: number): number =>
    (texts[index] ?? []).reduce((most, text) => Math.max(most, text.trim().length), 0)
  let best: number | null = null
  for (let index = 0; index < width; index += 1) {
    if ((words[index] ?? 0) === 0) continue
    if (
      best === null ||
      (words[index] ?? 0) > (words[best] ?? 0) ||
      ((words[index] ?? 0) === (words[best] ?? 0) && longest(index) > longest(best))
    )
      best = index
  }
  return best
}

/**
 * Which edge a column's values stand on.
 *
 * A column of numbers is a column where *every* value is one. One word among the digits moves
 * the column back to the left: `н/д` is not a word, it is a number that is not there, and the
 * heading must not travel for a value the document does not have. A heading does not vote -
 * it names the column; a merged cell votes for none of them; an empty cell says nothing.
 *
 * The row the table reads as its header is skipped as a whole, flags or no flags: an OCR
 * table's labels are `<td>` like everything else, and "Стоимость 1 кг" counted as a value
 * kept its own column left while its numbers stood right (ADR-0104).
 *
 * A row of итог is skipped too. It is not a value of the column - it says what the column
 * adds up to - and the document prints its label wherever the label fits: "Итого:" in the
 * column of "Количество кг" is what a смета looks like, and it must not turn that column
 * into a column of words.
 */
export function columnAligns(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
  width: number,
): ColumnAlign[] {
  const head = hasHeaderRow(rows) ? 1 : 0
  const votes: boolean[][] = []
  rows.forEach((row, index) => {
    if (index < head || isTotalRow(row.cells)) return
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

/**
 * How a preview lays out the columns of a table in a box that may be narrower than the table.
 *
 * A table on a page fills the width it is given; a preview stands in a citation panel 304 px
 * wide and in a search row 574 px wide, and the same table must be readable in both. The
 * rule is one measurement, not a column count: a column that hugs its content keeps its own
 * width (a number, a date, a short heading), one column of words takes the room that is left
 * and wraps inside it, and when even that does not fit the box scrolls sideways with its
 * edge shaded.
 *
 * The defect this replaces: `repeat(N, minmax(0, 1fr))` divided the box evenly, so the `№`
 * column of one digit took as much room as the product's name and, on eight columns, every
 * cell was drawn 69 px wide over a 130 px text (D8 of the fragment audit).
 */
export type PreviewColumn = { kind: ColumnKind; width: string }

/** The longest a column of words is allowed to be before it wraps: about 8 rem. */
export const FLOW_MAX = '8rem'

/** One column of a preview: `hug` takes its own width, `flow` wraps into the room left. */
export function previewColumns(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
  width: number,
  serverKinds?: readonly ColumnKind[],
  serverSlack?: number | null,
): PreviewColumn[] {
  const kinds =
    serverKinds && serverKinds.length === width ? serverKinds : columnKinds(rows, starts, width)
  // The one column of prose takes the surplus, and only up to the width a column of words
  // stays readable at: a bare `1fr` would let one name column eat the whole box and push
  // every number out of view on a wide screen. When every column hugs (`<= 16` chars), an
  // `auto` track lets CSS Grid stretch the slack column (or all columns for a pure-number
  // grid) to fill `min-w-full` instead of stopping row rules mid-box while keeping the grid's
  // `min-content` floor intact.
  const slack = serverSlack !== undefined ? serverSlack : slackColumn(rows, starts, width)
  return kinds.map((kind, index) => ({
    kind,
    // `min-content` is the narrowest a column can be without cutting a value - for a number
    // that is the whole number, so it never wraps. `minmax` is the same floor with a ceiling.
    width:
      kind === 'hug'
        ? width > 1 && (index === slack || slack === null)
          ? 'auto'
          : 'min-content'
        : index === slack
          ? 'minmax(min-content, 1fr)'
          : `minmax(min-content, ${FLOW_MAX})`,
  }))
}

/** The preview's grid template: measured columns, the last one taking the room left. */
export function previewTemplate(columns: readonly PreviewColumn[]): string {
  return columns.length > 0 ? columns.map((column) => column.width).join(' ') : 'minmax(0, 1fr)'
}

/**
 * Whether a box is hiding content past its right edge.
 *
 * The shade that says "this table goes on" is a promise, and a promise on a table that fits
 * is a lie: the prototype gave every box a shade at first, and an eight-column смета that
 * landed in 576 of 576 got a grey smear over the `Всего` column. So the shade follows a
 * measurement, not the presence of a table (ADR-0118, rejected option "тень у каждой
 * таблицы на всякий случай").
 *
 * One pixel of slack: a fractional device pixel ratio rounds `scrollWidth` and `clientWidth`
 * differently, and a box that fits exactly must not claim to be cut.
 */
export function overflows(box: { scrollWidth: number; clientWidth: number }, slack = 1): boolean {
  return box.scrollWidth - box.clientWidth > slack
}

/**
 * A row of a table as a reader reads it when the grid does not fit: one record, name above
 * value.
 *
 * The pairs are not "the phone mode" — they are the answer to the same measurement the grid
 * answers, and the measurement goes either way on the same four columns: a payment table is
 * 322 px wide, which fits a phone's 324 and not a citation panel's 304 (ADR-0118). One card
 * per *row*, never per cell: a card per cell would print the heading eight times and say
 * nothing the grid did not.
 */
export type PreviewPair = { name: string; value: string; numeric: boolean }

/**
 * What a column with no heading is called.
 *
 * A pair without a name is the value without a heading this whole change exists to stop, so
 * an unnamed column is numbered rather than left blank. `Колонка 2` is not a good name; it
 * is an honest one, and it says the document does not have a better one.
 */
export function pairName(name: string, index: number): string {
  const called = name.trim()
  return called || `Колонка ${index + 1}`
}

/**
 * The records a preview shows when it cannot show the grid.
 *
 * `starts` is `cellColumns(rows)` — the same grid geometry the grid mode aligns by — and
 * `headerIndex` is the row the caller treats as the heading (`-1` when the table has none),
 * because a table whose first row is not a heading has one more body row and one less name.
 *
 * A cell that spans columns is one value under the heading of the first column it covers:
 * naming it once is honest, and repeating it for every covered column would invent values
 * the row does not have.
 *
 * An empty cell is not a pair. In a paper estimate a blank field means "nothing was counted
 * here", so drawing it as `Цена —` spends a line on the absence of a value; a row whose two
 * right-hand columns are filled would put six of those lines above the two numbers a reader
 * came for. Dropping the pair loses nothing: the value it would print is empty.
 */
export function previewPairs(
  rows: readonly TableRow[],
  headerIndex: number,
  starts: readonly (readonly number[])[],
  width: number,
): PreviewPair[][] {
  const heading = headerIndex >= 0 ? rows[headerIndex] : undefined
  const names = Array.from({ length: width }, (_, index) =>
    pairName(heading?.cells[index]?.text ?? '', index),
  )
  return rows.flatMap((row, index) => {
    if (index === headerIndex) return []
    const record = row.cells.flatMap((cell, at) => {
      // A blank field is not a value; see the note above `previewPairs`.
      if (cell.text.trim() === '') return []
      const column = starts[index]?.[at] ?? at
      return [
        {
          name: names[column] ?? pairName('', column),
          value: cell.text,
          numeric: cell.numeric ?? isNumericCell(cell.text),
        },
      ]
    })
    // A row with nothing in any cell is not a record: `windowRows` already drops these, and a
    // caller that hands `previewPairs` a raw export should get the same answer.
    return record.length > 0 ? [record] : []
  })
}
