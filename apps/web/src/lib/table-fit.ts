/**
 * How wide each column of a table stands.
 *
 * Five columns of a contract used to share the width evenly, because a `<table>` with
 * `width: 100%` is a table with five columns of a fifth each: the "№" column of one digit
 * took as much room as the product's name, and the name was squeezed into the same box.
 * The reader saw five equal lanes and could not tell which of them was the point of the
 * table.
 *
 * A column is as wide as what it holds: the heading, the widest number, the longest word of
 * a product name. Narrow columns hug their content, one column takes the rest, and no column
 * is allowed to crush a heading until it breaks a word in half.
 */

import { isNumericCell, type TableRow } from './page-table'

/** Below this many characters a cell is a label or a number, not a sentence. */
const NARROW = 12
/** The longest word a cell can hold without forcing its column wider than the words. */
function longestWord(text: string): number {
  return text
    .trim()
    .split(/\s+/u)
    .reduce((longest, word) => Math.max(longest, word.length), 0)
}

/**
 * The width class of one column, from the widest thing it holds.
 *
 * `auto` for a column of numbers, dates and short labels: the browser sizes it exactly, and
 * a table whose numbers sit on one line reads down its digits. A long column - a product
 * name, a description - is `min`-sized to its longest word and takes the rest of the width,
 * so prose wraps in the space that is left instead of widening the table.
 */
export function columnWidth(texts: readonly string[]): 'auto' | 'min' {
  const widest = texts.reduce((width, text) => Math.max(width, longestWord(text)), 0)
  return widest > NARROW ? 'min' : 'auto'
}

/**
 * The widths of a table's columns, in grid order.
 *
 * A merged heading is the exception: "Показатель за 2025 год" over three columns says
 * nothing about how wide one of them should be, so its span is counted as nothing and the
 * columns under it are sized by what stands in them.
 *
 */
export function columnWidths(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
  width: number,
): ('auto' | 'min')[] {
  const texts: string[][] = Array.from({ length: width }, () => [])
  rows.forEach((row, index) => {
    row.cells.forEach((value, at) => {
      // A cell that spans columns is not a column's own text: counting it once would widen
      // the first column of the span for a heading that belongs to all of them.
      if ((value.colspan ?? 1) > 1) return
      const column = starts[index]?.[at] ?? 0
      const into = texts[column]
      if (!into) return
      into.push(value.text)
    })
  })
  return texts.map((values) => columnWidth(values))
}

/**
 * Which edge a column's values stand on, read from the values themselves.
 *
 * A heading cannot answer this about itself: "Стоимость 1 кг" is not a number, it is the name
 * of a column of numbers, and asking whether the heading is numeric put it at the left edge
 * while its digits stood at the right - the eye crossing half the column to pair them. The
 * column decides: when what stands in it is numbers, its heading stands over them.
 */
export function columnAligns(
  rows: readonly TableRow[],
  starts: readonly (readonly number[])[],
  width: number,
): ('left' | 'right')[] {
  const votes: boolean[][] = Array.from({ length: width }, () => [])
  rows.forEach((row, index) => {
    row.cells.forEach((cell, at) => {
      // A heading is not a value: it names the column, so it does not vote on its edge. A
      // merged cell spans several columns and votes for none of them.
      if (cell.header || (cell.colspan ?? 1) > 1 || cell.text.trim() === '') return
      const into = votes[starts[index]?.[at] ?? 0]
      if (into) into.push(isNumericCell(cell.text))
    })
  })
  // A column of numbers is a column where *every* value was one; one word among the digits
  // - "н/д" is not a word, it is a missing number - moves the column back to the left.
  return votes.map((column) => (column.length > 0 && column.every(Boolean) ? 'right' : 'left'))
}
